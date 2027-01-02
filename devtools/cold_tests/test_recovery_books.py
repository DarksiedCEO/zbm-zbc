"""A recovery for any number of payments (ADR 0062): Finance's books against Stripe's own list of movements. Made-up companies of every size and age, and histories by chance.
The books of the real Finance are judged in test_every_day_of_a_business.py; here its keys are read in its own code."""
import ast
import hashlib
import json
import random
import re
import sys
import time
import unittest
from types import SimpleNamespace as NS
from datetime import datetime, timezone

import _runtime_path  # noqa: F401
import advice
import after_recovery
import recovery_books as r
from under_way import SILENCE

DAY = 86400
START = 1790960400


def iso(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


class Company:
    """Books in Finance's form and the Stripe account beside them. ``book=False``: it happened at Stripe after the backup."""

    def __init__(self, clients=0, days_apart=0):
        self.lines, self.events, self.previous, self.epoch, self.heads, self.n = [], [], '0' * 64, None, {}, 0
        self.txns, self.charges, self.refunds, self.disputes, self.payouts, self.at = {}, {}, {}, {}, {}, START
        self.other_money = 0
        self.sessions = {}  # the pages that clients pay on
        self.intents = {}  # the state of a payment, where its charge does not say it
        self.left_out = {}  # refunds that Stripe has and its list does not
        self.hidden, self.marks = set(), {}  # names that Stripe has and its lists do not show; payments that Finance's own page has marked with their invoice (stripe_incoming.py)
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

    def book(self, key, cents, other='1100', memo=None, entity='zbm', reverses=None, mine='1060'):
        """Moves ``cents`` on Stripe's balance."""
        self.n += 1
        usd = lambda c: f'{abs(c) // 100}.{abs(c) % 100:02d}'
        sides = [(mine, cents), *(other.items() if isinstance(other, dict) else [(other, -cents)])]
        money = usd(sum(max(c, 0) for _, c in sides))
        lines = [{'account': a.split()[0], 'subledger': (a + ' client:x' if a == '1100' else a).partition(' ')[2] or None, 'debit': usd(max(c, 0)), 'credit': usd(min(c, 0))} for a, c in sides]
        e = {'entry_id': f'je-{self.n}', 'entity': entity, 'lines': lines, 'memo_code': memo or key.split('|')[0], 'source': {'kind': 'receipt', 'id': key, 'on': '2026-10-02'},
             'idempotency_key': key, 'reverses_entry_id': reverses, 'approval_ref': None, 'prev_entry_sha256': self.heads.get(entity), 'ledger_event_id': f'le-{self.n}'}
        e['entry_sha256'] = self.heads[entity] = r.digest(e)
        seq = len(self.lines) + 1
        says = {'entry_id': e['entry_id'], 'entity': entity, 'flow': e['memo_code'], 'total': money, 'content_sha256': r.digest({k: e[k] for k in r.CONTENT}), 'lines': len(lines),
                'source_kind': 'receipt', 'source_id': key, 'rk': f'rk-{self.n}', 'seq': seq}
        self.event(e['ledger_event_id'], 'journal_entry_posted', e['entry_id'], says)
        self.write('journal', [['journal', e]], [{'event_id': e['ledger_event_id'], 'event_type': 'journal_entry_posted', 'rk': f'rk-{self.n}', 'payload_sha256': r.digest(says)}])
        return e['entry_id']

    def put(self, coll, key, **rec):
        if coll == 'invoices' and key.startswith('fin-inv-') or coll == 'receipts' and (rec.get('stripe') or str(rec.get('invoice_id')).startswith('fin-inv-')):
            rec = {'total' if coll == 'invoices' else 'amount': '1500.00', **rec}  # Finance has none without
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
        self.refunds[rid] = {'id': rid, 'payment_intent': 'pi_' + name, 'charge': 'ch_' + name, 'balance_transaction': tid, 'failure_balance_transaction': None, 'status': 'succeeded', 'amount': cents, 'created': self.at}
        if book:
            self.book('F7r|' + tid, -cents)
        return rid

    def dispute(self, name, cents, status='needs_response', book=True):
        did = 'du_' + name
        tid = self.txn(-cents, 1500, did, 'adjustment')
        self.disputes[did] = {'id': did, 'payment_intent': 'pi_' + name, 'charge': 'ch_' + name, 'status': status, 'balance_transactions': [self.txns[tid]], 'created': self.at}
        if book:
            self.book('F7|' + tid, -cents, '1300')
            self.book('F7f|' + tid, -1500, '5030')
            self.put('stripe_disputes', did, status=status, finalized=False)

    def payout(self, cents, book=True, status='paid', name='po_1'):
        self.txn(-cents, 0, name, 'payout')
        self.payouts[name] = {'id': name, 'amount': cents, 'status': status, 'created': self.at, 'arrival_date': self.at, 'livemode': False}
        if book:
            self.book('F13p|' + name, -cents, '1010')

    def hears(self, kind, thing, status='x'):
        """Finance has handled an event of this thing. status: what it wrote down of it."""
        self.n += 1
        self.put('stripe_events', f'evt_{self.n}', type=kind, object_id=thing, status=status, at=iso(self.at))

    def payment_intents(self):
        of = {c['payment_intent']: 'processing' if c['status'] == 'pending' else 'requires_payment_method' if c['status'] == 'failed' and not c['failure_balance_transaction'] else 'succeeded' for c in self.charges.values() if c.get('payment_intent')}
        charge = {c['payment_intent']: c for c in self.charges.values() if c.get('payment_intent')}
        return {pi: {'id': pi, 'status': state, 'created': charge[pi]['created'] if pi in charge else self.at, 'livemode': False, 'latest_charge': charge[pi]['id'] if pi in charge else None, 'amount': charge[pi]['amount'] if pi in charge else 150000,
                     'metadata': {'invoice_id': self.marks[pi], 'entity': 'zbm'} if pi in self.marks else {}} for pi, state in {**of, **self.intents}.items()}

    def answer(self, path, q):
        if path == '/v1/account':
            return {'id': 'acct_x'}
        if path == '/v1/balance':
            net = sum(t['net'] for t in self.txns.values())
            return {'livemode': False, 'available': [{'amount': 0, 'currency': 'usd'}], 'pending': [{'amount': net, 'currency': 'usd'}, {'amount': self.other_money, 'currency': 'eur'}]}
        lists = {'/v1/payouts': self.payouts, '/v1/balance_transactions': self.txns, '/v1/charges': self.charges, '/v1/refunds': self.refunds, '/v1/disputes': self.disputes, '/v1/checkout/sessions': self.sessions, '/v1/payment_intents': self.payment_intents()}
        if path not in lists:  # one thing by its name
            kind, _, name = path.rpartition('/')
            return lists[kind].get(name) or (self.left_out.get(name) if kind == '/v1/refunds' else None)
        rows = [x for x in reversed(lists[path].values()) if x['id'] not in self.hidden or set(q) & {'payment_intent', 'charge'}]  # asked for what belongs to one payment Stripe says it
        rows = [x for x in rows if all(r.bare(x.get(k)) == q[k] for k in ('payment_intent', 'charge') if k in q)]
        at = next((n + 1 for n, x in enumerate(rows) if x['id'] == q.get('starting_after')), 0)
        return {'object': 'list', 'data': rows[at:at + int(q['limit'])], 'has_more': at + int(q['limit']) < len(rows)}

    def call(self, method, path, query=None):
        assert method == 'GET', method  # nothing is ever changed at Stripe
        said = self.answer(path, dict(query))
        return ('ok', 200, said) if said is not None else ('http', 404, None)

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

    def test_a_dispute_that_was_lost_for_good_and_then_won(self):
        """Finance takes no event of it any more. It is booked by hand where Finance has booked the loss: the client's account, or the losses. On 2070 it takes only the reversal of an entry, so there the loss is taken back first (round 17, items 10, 11 and 23)."""
        for took, side in (('1100', 'credit 1100'), ('5030', 'credit 5030'), ('2070', 'credit 1300'), (None, 'credit 1100')):
            for final, status in ((True, 'lost'), (False, 'lost'), (True, 'won')):
                x = Company(1)
                x.dispute('c0', 30000)
                x.disputes['du_c0'].update(status='won')
                if took:
                    x.book('F7l|du_c0', -30000, took, mine='1300')
                loss = f'je-{x.n}'
                x.put('receipts', 'rct_c0', invoice_id=None if took in (None, '2070') else 'inv_c0', stripe={'payment_intent': 'pi_c0'})
                x.put('stripe_disputes', 'du_c0', status=status, finalized=final)
                final = final and status == 'lost'
                x.disputes['du_c0']['balance_transactions'].append(x.txns[x.txn(30000, -1500, 'du_c0', 'adjustment')])
                money, fee = x.report()['missing']
                self.assertEqual([m['do'].startswith(r.LOST_FOR_GOOD) for m in (money, fee)], [final] * 2)
                if final:
                    for m in (money, fee):  # the entry that it asks for is the one that ends it
                        x.book(f'corr|{r.label(m)}', m['cents'], side[7:] if m is money else '5030', memo='correction')
                    self.assertEqual(x.report()['missing'], [])
                    for m, e in ((money, x.n - 1), (fee, x.n)):
                        x.book(f'corr|back-{e}', -m['cents'], side[7:] if m is money else '5030', memo='correction', reverses=f'je-{e}')
                    if took == '2070':  # Finance would take the same reversal a second time: whoever has made it is not told to make it again; if that was turned round too, he is
                        for wants in (False, True):
                            x.book(f'corr|{wants}', 30000 if not wants else -30000, '2070', memo='correction', mine='1300', reverses=loss if not wants else f'je-{x.n}')
                            self.assertEqual([m['do'].count('by an exact reversal') for m in x.report()['missing']], [wants, 0])
                    self.assertEqual((side in money['do'], 'credit 5030' in fee['do'], r.THE_LOSS_BACK % (loss, '300.00') in money['do'], r.BOTH_STAY % '300.00' in money['do'], '2070' in fee['do']), (True, True, took == '2070', took is None, False), took)

    def test_only_a_part_of_what_was_lost_comes_back(self):
        """Then the reversal of the loss would be too much."""
        x = Company(1)
        x.dispute('c0', 30000)
        x.disputes['du_c0'].update(status='won')
        x.book('F7l|du_c0', -30000, '2070', mine='1300')
        x.put('stripe_disputes', 'du_c0', status='lost', finalized=True)
        x.disputes['du_c0']['balance_transactions'].append(x.txns[x.txn(10000, 0, 'du_c0', 'adjustment')])
        money, = x.report()['missing']
        self.assertEqual(('reversal: POST' in money['do'], 'credit 1100' in money['do'], money['do'].endswith(r.BOTH_STAY % '100.00')), (False, True, True))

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
        self.assertEqual((got['missing'], [(w['whose'], w['payment']) for w in got['on_its_way']]), ([], [('pi_w', 'pi_w')]))

    def test_a_payout_taken_back(self):
        x = Company(1)
        x.payout(1000)
        x.txn(1000, 0, 'po_1', 'payout_failure')
        x.payouts['po_1']['status'] = 'failed'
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
        self.x.hears('charge.refunded', 'ch_' + self.name)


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
        x.book('corr|1', -40000, '1100', memo='correction')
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
                    x.book(f"corr|{m.get('request_id', r.label(m))}", m['cents'], m['other'], memo='correction')
                self.assertEqual((x.report()['missing'], x.report()['disagree']), ([], []))

    def test_a_refund_that_stripe_has_not_paid_yet(self):
        """The balance does not cover it: it is given back for the client, and no line moves yet."""
        x = Company(1)
        x.refund('c0', 1000)
        x.refunds['re_w'] = {'id': 're_w', 'payment_intent': 'pi_c0', 'balance_transaction': None, 'failure_balance_transaction': None, 'status': 'pending', 'amount': 5000, 'created': x.at}
        for booked, differs in ((None, 0), ('F7r|pi_c0|60.00', 5000)):  # Finance has not heard of it, and it has
            if booked:
                x.book(booked, -5000)
            self.assertEqual((x.report()['missing'], [(w['id'], w['state'], w['cents'], w['differs']) for w in x.report()['on_its_way']]), ([], [('re_w', 'pending', -5000, differs)]))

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

    def test_while_finance_works_an_earlier_one_is_still_missed(self):
        """R41-CF-4: only what the ledger heard after the last line of the log is of now."""
        x = Company(1)
        x.event('le-lost', 'journal_entry_posted', 'je-lost', {})
        x.write('put', [])
        self.refuses('the ledger knows a booking', lambda: r.Books(b''.join(line + b'\n' for line in x.lines), x.events, works=True))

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
            x.payout(c, book=False, name=f'po_old{n}')
        x.at = START
        x.pay('new')
        return x

    def test_one_entry_by_hand(self):
        x = self.company([100000, 50000])
        got = x.report()
        left = sum(t['net'] for t in x.txns.values() if t['created'] < START)
        self.assertEqual([(m['type'], m['cents']) for m in got['missing']], [('older than Finance', left)])
        self.assertIn(f'one entry by hand for all of them: a correction, debit 1060 {left // 100}.{left % 100:02d}', got['missing'][0]['do'])
        self.assertIn('Finance books this too', got['missing'][0]['do'])
        self.assertEqual((got['older_than_finance']['lines'], got['older_than_finance']['what'], got['disagree']), (30 * 2 + 1 + 2 + 2, 'these lines are older than the first line of the log of Finance', []))
        x.book('corr|1', left, '3000', memo='correction')
        got = x.report()
        self.assertEqual((got['missing'], got['disagree'], [(h['cents'], h['may_come_later']) for h in got['by_hand']]), ([], [], [(left, True)]))
        x.pay('later', book=False)  # and life goes on
        self.assertEqual([m['payment'] for m in x.report()['missing']], ['pi_later', 'pi_later'])

    def test_all_of_it_was_paid_out(self):
        """Nothing can be booked for nothing, and nothing is missing."""
        x = self.company([])
        x.payout(sum(t['net'] for t in x.txns.values() if t['created'] < START), book=False, name='po_all')
        x.txns[f'txn_{len(x.txns)}']['created'] = START - 5
        self.assertEqual((x.report()['missing'], x.report()['disagree'], x.report()['older_than_finance']['cents']), ([], [], 0))

    def test_thousands_of_lines_are_still_one(self):
        x = Company()
        x.at -= 400 * DAY
        for n in range(r.LISTED * 5):
            x.txn(100, 0, None, 'other')
        x.at = START
        x.pay('new')
        self.assertEqual([(m['type'], m['cents']) for m in x.report()['missing']], [('older than Finance', r.LISTED * 500)])

    def test_it_sold_in_another_currency(self):
        x = self.company([])
        for c in (500, -500):
            x.txns[x.txn(c, 0, None, 'other')].update(currency='eur', created=START - 9)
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
        for days, begins in ((0, 'have Stripe send payment_intent.succeeded of pi_late again'), (30, 'no event brings it any more: book it by one correction, debit 1060 1500.00 and credit 1100 client:')):
            x.at += days * DAY
            self.assertTrue(x.report()['missing'][0]['do'].startswith(begins))

    def test_a_payout_below_zero_is_booked_by_nobody(self):
        x = Company(1)
        x.payout(-40000, book=False, name='po_minus')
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
        x.book('corr|1', 150000, memo='correction')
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


class ByThingAndState(Any):
    """R41-REV-1, REV-2: the table of INTERFACE.md 4e."""

    def said(self, x):
        got = x.report()
        return [(m['id'], m['cents'], m['by']) for m in got['missing']], [(w['id'], w['state'], w['differs']) for w in got['on_its_way']]

    def test_a_payout(self):
        for status, back, known, missing, way in (
                ('pending', 0, 0, [], [('txn_2', 'pending', -5000)]), ('in_transit', 0, 0, [], [('txn_2', 'in_transit', -5000)]), ('paid', 0, 0, [('txn_2', -5000, 'event')], []), ('paid', 0, 1, [], []),
                ('in_transit', 0, 1, [], []),  # the bank line named it before Stripe did
                ('failed', 0, 0, [], [('txn_2', 'failed', -5000)]), ('canceled', 0, 0, [], [('txn_2', 'canceled', -5000)]),  # its money is not back yet
                ('failed', 1, 0, [], []), ('canceled', 1, 0, [], []), ('failed', 1, 1, [('txn_3', 5000, 'event')], []), ('canceled', 1, 1, [('txn_3', 5000, 'hand')], [])):
            with self.subTest(status, back=back, booked=known):
                x = Company(1)
                x.payout(5000, book=bool(known), status=status)
                if back:
                    x.txn(5000, 0, 'po_1', 'payout_failure' if status == 'failed' else 'payout_cancel')
                self.assertEqual(self.said(x), (missing, way))
                self.assertEqual(all(w['do'].startswith('wait, and book nothing') for w in x.report()['on_its_way']), True)

    def test_a_payout_below_zero(self):
        x = Company(1)
        x.payout(-5000, book=False, status='in_transit')
        self.assertEqual(self.said(x), ([], [('txn_2', 'in_transit', 5000)]))
        x.payouts['po_1']['status'] = 'paid'
        self.assertEqual(self.said(x), ([('txn_2', 5000, 'hand')], []))

    def test_the_event_of_a_payout_is_as_old_as_its_arrival(self):
        x = Company(1)
        x.payout(5000, book=False)
        x.payouts['po_1']['arrival_date'] = x.at + 5 * DAY
        for days, by in ((32, 'event'), (3, 'hand')):
            x.at += days * DAY
            self.assertEqual(self.said(x)[0][0][2], by)

    def test_several_loose_refunds_of_one_payment(self):
        """REV-2: which of them Finance has heard of, in any mixture with others that are done."""
        for heard in range(8):
            for dead in range(8):
                with self.subTest(heard=heard, dead=dead):
                    x = Company(1)
                    x.refund('c0', 300)
                    total = 300
                    for n, cents in enumerate((1000, 2000, 4000)):
                        x.refunds[f're_w{n}'] = {'id': f're_w{n}', 'payment_intent': 'pi_c0', 'balance_transaction': None, 'failure_balance_transaction': None, 'amount': cents, 'created': x.at + n, 'status': 'failed' if dead >> n & 1 else 'pending'}
                        if heard >> n & 1:
                            total += cents
                            x.book(f'F7r|pi_c0|{total // 100}.{total % 100:02d}', -cents)
                    missing, way = self.said(x)
                    self.assertEqual(missing, [(f're_w{n}', c, 'event') for n, c in enumerate((1000, 2000, 4000)) if heard & dead >> 0 & 1 << n])
                    self.assertEqual(way, [(f're_w{n}', 'pending', c if heard >> n & 1 else 0) for n, c in enumerate((1000, 2000, 4000)) if not dead >> n & 1])

    def test_what_came_and_went(self):
        """R41-CF-4. A payment and its failure are only dropped together, if they are of one payment and nothing is left of them."""
        def company(back, whose):
            x = Company(1)
            for n in ('a', 'b'):
                x.pay(n, 10000, 500, book=False)
            x.charges['ch_' + whose].update(status='failed', failure_balance_transaction=x.txn(back, 0, 'ch_' + whose, 'payment_failure_refund'))
            return x.report()
        got = company(-10000, 'a')
        self.assertEqual(([(m['whose'], m['cents']) for m in got['missing']], [m['cents'] for m in got['came_and_went']]), ([('pi_a', -500), ('pi_b', 10000), ('pi_b', -500)], [10000, -10000]))
        got = company(-9000, 'a')
        self.assertEqual((len(got['missing']), got['came_and_went']), (5, []))

    def test_a_failure_alone_is_missing(self):
        x = Company(1)
        x.charges['ch_c0'].update(status='failed', failure_balance_transaction=x.txn(-150000, 0, 'ch_c0', 'payment_failure_refund'))
        self.assertEqual([(m['type'], m['cents']) for m in x.report()['missing']], [('payment_failure_refund', -150000)])

    def test_an_open_dispute_whose_event_is_too_old(self):
        x = Company(1)
        x.dispute('c0', 30000, book=False)
        self.assertEqual([m[2] for m in self.said(x)[0]], ['event', 'event'])
        x.at += 30 * DAY
        self.assertEqual(([m for m in self.said(x)[0]], [w[1] for w in self.said(x)[1]]), ([], ['needs_response'] * 2))  # its next event brings all its lines
        x.disputes['du_c0']['status'] = 'lost'
        self.assertEqual([m[2] for m in self.said(x)[0]], ['hand', 'hand'])

    def test_only_one_way_at_a_time(self):
        """R41-NEM-3: a correction is named only when the event was heard for nothing or cannot come any more."""
        x = Company(1)
        x.payout(5000, book=False)
        do = x.report()['missing'][0]['do']
        self.assertEqual(('Book nothing by hand' in do, 'correction' in do), (True, False))
        x.hears('payout.created', 'po_1')  # that is not the one
        self.assertEqual(self.said(x)[0][0][2], 'event')
        x.hears('payout.paid', 'po_1')
        do = x.report()['missing'][0]['do']
        self.assertEqual(('Finance has heard of it' in do, 'credit 1060 50.00' in do, 'again (Dashboard' in do), (True, True, False))

    def test_a_state_that_nobody_knows(self):
        for coll in ('payouts', 'refunds', 'charges'):
            x = Company(1)
            x.payout(100)
            x.refund('c0', 100)
            next(iter(getattr(x, coll).values()))['status'] = 'resting'
            self.refuses('a state that this program does not know', x.report)


class ShortLists(Any):
    """R41-BLA-1."""

    def test_a_movement_whose_object_is_not_in_its_list(self):
        for coll in ('charges', 'refunds', 'disputes', 'payouts'):
            with self.subTest(coll):
                x = Company(2)
                x.refund('c0', 100)
                x.dispute('c1', 100)
                x.payout(100)
                there = dict(getattr(x, coll))
                getattr(x, coll).clear()
                exc = self.refuses('a list of Stripe is short; ask again', x.report)
                self.assertEqual((hasattr(exc, 'accept'), len(exc.names)), (False, 1))
                getattr(x, coll).update(there)
                self.assertEqual((x.report()['missing'], x.report()['disagree']), ([], []))

    def test_a_dispute_without_money(self):
        x = Company(1)
        x.disputes['du_w'] = {'id': 'du_w', 'payment_intent': 'pi_c0', 'status': 'warning_needs_response', 'balance_transactions': [], 'created': x.at}
        x.put('stripe_disputes', 'du_w', status='warning_needs_response')
        self.assertEqual(x.report()['disagree'], [])
        real = x.answer
        x.answer = lambda path, q: {**real(path, q), 'data': []} if path == '/v1/disputes' else real(path, q)
        self.refuses('a list of Stripe is short', x.report)

    def test_an_object_that_does_not_name_its_line_blocks_nothing(self):
        x = Company(1)
        x.refund('c0', 100)
        x.charges['ch_c0']['balance_transaction'] = x.refunds['re_1']['balance_transaction'] = None
        x.refunds['re_1']['status'] = 'failed'
        self.assertEqual((x.report()['missing'], x.report()['disagree']), ([], []))


class ByHandAndTime(Any):
    """R41-NEM-1."""

    def by_hand(self, x, cents, reverses=None, other='1010'):
        return x.book(f'corr|{x.n}', cents, other, memo='correction', reverses=reverses)

    def test_an_entry_and_its_reversal_are_nothing(self):
        for late in (0, 1):
            with self.subTest(late=late):
                x = Company(1)
                x.payout(50000, book=False)
                first = self.by_hand(x, -50000)
                x.book('F13p|po_1', -50000, '1010')
                if not late:
                    self.by_hand(x, 50000, first)
                x.at += 3600
                x.payout(50000, book=False, name='po_2')
                x.at += 3600
                if late:
                    self.by_hand(x, 50000, first)
                got = x.report()
                self.assertEqual(([m['whose'] for m in got['missing']], got['disagree'], got['by_hand']), (['po_2'], [], []))
                again = self.by_hand(x, 50000)  # and three of them are one again
                self.by_hand(x, -50000, again)
                self.by_hand(x, 50000, again)
                self.assertEqual([d['booked_cents'] for d in self.refuses('disagree', x.report).report['disagree']], [50000])

    def test_two_that_take_each_other_back_without_saying_so(self):
        """The loud answer: the payout is missing, and its event ends it soundly."""
        for order in ((-50000, 50000), (50000, -50000)):
            x = Company(1)
            x.payout(50000, book=False)
            for c in order:
                self.by_hand(x, c)
            got = x.report()
            self.assertEqual(([m['whose'] for m in got['missing']], got['disagree'], [(h['cents'], h['cancel']) for h in got['by_hand']]), (['po_1'], [], [(0, True)]))
            self.assertEqual(len(got['missing'][0]['perhaps_booked_by']), 1)
            x.book('F13p|po_1', -50000, '1010')
            self.assertEqual((x.report()['missing'], x.report()['disagree']), ([], []))

    def test_an_entry_is_never_for_a_younger_line(self):
        x = Company(1)
        self.by_hand(x, -1000, other='5020')
        x.at += 3600
        x.txn(-1000, 0, None, 'stripe_fee')
        got = self.refuses('disagree', x.report).report
        self.assertEqual((len(got['missing']), len(got['disagree'])), (1, 1))

    def test_two_of_the_same_sum(self):
        x = Company(1)
        for _ in range(2):
            x.txn(-1000, 0, None, 'stripe_fee')
            x.at += 30 * DAY
        entry = self.by_hand(x, -1000, other='5020')
        got = x.report()
        self.assertEqual(([(m['id'], m.get('perhaps_booked_by'), m['cents']) for m in got['missing']], got['by_hand']), ([('txn_2', [entry], -1000), ('txn_3', [entry], -1000), (entry, None, 1000)], []))  # nobody guesses for which
        self.by_hand(x, -1000, other='5020')
        self.assertEqual((x.report()['missing'], [h['for'] for h in x.report()['by_hand']]), ([], [['txn_2'], ['txn_3']]))

    def test_one_that_is_on_its_way_was_booked_by_hand(self):
        x = Company(1)
        x.payout(50000, book=False, status='in_transit')
        entry = self.by_hand(x, -50000)
        got = x.report()
        self.assertEqual(([(m['type'], m['id'], m['cents']) for m in got['missing']], got['disagree'], got['explained']['difference_cents']), ([('by hand, and on its way', entry, 0)], [], 0))
        self.by_hand(x, 50000, entry)
        self.assertEqual((x.report()['missing'], len(x.report()['on_its_way'])), ([], 1))

    def test_by_hand_and_by_its_event(self):
        x = Company(1)
        x.payout(50000, book=False)
        self.by_hand(x, -50000)
        self.assertEqual(x.report()['missing'], [])
        x.book('F13p|po_1', -50000, '1010')
        self.assertEqual([d['booked_cents'] for d in self.refuses('disagree', x.report).report['disagree']], [-50000])

    def test_a_sum_that_fits_by_chance_hides_no_payment(self):
        x = Company(1)
        x.pay('late', 10000, 0, book=False)
        x.payout(15000, book=False)
        self.by_hand(x, -5000)
        got = self.refuses('disagree', x.report).report
        self.assertEqual((len(got['missing']), len(got['disagree'])), (2, 1))


class TheEntryOfThisLine(Any):
    """R46-REV-2: an entry by hand is for the line whose accounts, client and sum it has; its name (request_id) says which one of several. Before, it was for the oldest line of its sum, whoever the client was."""
    A, B = 'fin-inv-' + 'A' * 26, 'fin-inv-' + 'B' * 26

    def two(self, clients=('a', 'b'), fee=500):
        """Payments of the same price that no event brings any more: txn_1 of the first client, txn_2 of the second."""
        x = Company()
        for name, client in zip((self.A, self.B), clients):
            x.put('invoices', name, client_id=client, status='issued')
        for n, name in zip('ab', (self.A, self.B)):
            x.pay(n, 120000, fee, book=False)
            x.sessions['cs_' + n] = {'id': 'cs_' + n, 'client_reference_id': name, 'status': 'complete', 'payment_intent': 'pi_' + n, 'amount_total': 120000, 'created': x.at, 'expires_at': x.at}
            x.at += 60
        x.at += 40 * DAY
        return x

    def missing(self, x, **names):
        """-> {the name that a line asks for: the line}; and the sums are right, in whatever state."""
        got = x.report(r.SHOW)
        self.assertEqual(got['stripe_balance_cents'] - got['booked_balance_cents'], got['explained']['missing_cents'] + got['explained']['disagree_cents'])
        self.assertNotIn(advice.ITS_NAME, json.dumps(got))
        self.assertEqual([d['booked_cents'] for d in got['disagree']], names.get('disagree', []))
        for m in got['missing']:
            if 'not clear' not in m['type']:
                self.assertEqual((m['by'] == 'hand', f'with request_id {m.get("request_id")} and the same in its notes' in m['do']), (m['by'] == 'hand', m['by'] == 'hand'))
        return {m.get('request_id', r.label(m)): m for m in got['missing']}

    def hand(self, x, name, cents=120000, other='1100 client:b', **more):
        return x.book('corr|' + name, cents, other, memo='correction', **more)

    def unclear(self, x, entry, lines, *says):
        """The entry has a line of its own that takes it out again; the lines it may be for stay, and say: look at it first."""
        got = self.missing(x)
        self.assertEqual((got[entry]['type'], got[entry]['by']), ('by hand, and not clear', 'hand'))
        for word in (entry, f'by a correction that reverses {entry}, then', *says):
            self.assertIn(word, got[entry]['do'])
        self.assertEqual({n for n, m in got.items() if m.get('perhaps_booked_by')}, set(lines))
        for n in lines:
            self.assertEqual((got[n]['perhaps_booked_by'], got[n]['do'].startswith(f'first look at the entry {entry}, ')), ([entry], True))
        return got

    def test_the_younger_client_first(self):
        """Named, or without a name as before: B's entry is for B's line, and then A's for A's. Also the other way round."""
        for first, second in (('b', 'a'), ('a', 'b')):
            for named in (True, False):
                with self.subTest(first=first, named=named):
                    x = self.two()
                    line = {'a': 'txn_1', 'b': 'txn_2'}
                    self.assertEqual(set(self.missing(x)), {'txn_1', 'txn_1-fee', 'txn_2', 'txn_2-fee'})
                    self.hand(x, line[first] if named else 'mine-1', other='1100 client:' + first)
                    self.assertEqual(set(self.missing(x)), {line[second], 'txn_1-fee', 'txn_2-fee'})
                    self.assertIn('credit 1100 client:%s 1200.00' % second, self.missing(x)[line[second]]['do'])
                    self.hand(x, line[second] if named else 'mine-2', other='1100 client:' + second)
                    self.assertEqual(set(self.missing(x)), {'txn_1-fee', 'txn_2-fee'})

    def test_the_fee_of_the_younger_first(self):
        x = self.two()
        self.hand(x, 'txn_2-fee', -500, '5020')
        self.assertEqual(set(self.missing(x)), {'txn_1', 'txn_1-fee', 'txn_2'})
        self.hand(x, 'txn_1-fee', -500, '5020')
        self.assertEqual(set(self.missing(x)), {'txn_1', 'txn_2'})

    def test_a_fee_without_a_name_fits_two(self):
        x = self.two()
        entry = self.hand(x, 'mine-1', -500, '5020')
        got = self.unclear(x, entry, ['txn_1-fee', 'txn_2-fee'], 'carries no name', 'txn_1: credit 1060 5.00 and debit 5020 5.00; txn_2: ')
        self.assertEqual(set(got), {entry, 'txn_1', 'txn_1-fee', 'txn_2', 'txn_2-fee'})
        self.hand(x, 'mine-2', -500, '5020')  # one for each: nothing is to be guessed
        self.assertEqual(set(self.missing(x)), {'txn_1', 'txn_2'})

    def test_two_payments_of_one_client(self):
        x = self.two(('b', 'b'), 0)
        entry = self.hand(x, 'mine-1')
        self.unclear(x, entry, ['txn_1', 'txn_2'])
        self.hand(x, 'mine-2', -120000, reverses=entry)
        self.hand(x, 'txn_2')
        self.assertEqual(set(self.missing(x)), {'txn_1'})

    def test_an_entry_to_the_wrong_client(self):
        """It carries A's name and credits B: it is neither for A's line nor for B's. Taken back, the next free name is asked for, as often as it is needed."""
        x = self.two(fee=0)
        for again in ('', '-2', '-3'):
            entry = self.hand(x, 'txn_1' + again)
            got = self.unclear(x, entry, [f'txn_1-{len(again) and int(again[1]) + 1 or 2}'], 'debit 1060 1200.00, credit 1100 client:b 1200.00, but the line whose name it carries is txn_1: debit 1060 1200.00 and credit 1100 client:a 1200.00')
            self.assertIn('txn_2', got)
            self.hand(x, 'back-' + entry, -120000, reverses=entry)
        self.assertEqual(set(self.missing(x)), {'txn_1-4', 'txn_2'})
        self.hand(x, 'txn_1-4', other='1100 client:a')
        self.assertEqual(set(self.missing(x)), {'txn_2'})

    def test_a_name_with_other_facts_closes_nothing(self):
        for cents, other, says in ((12000, '1100 client:a', 'debit 1060 120.00, credit 1100 client:a 120.00'), (120000, '4110', 'credit 4110 1200.00'), (-120000, '1100 client:a', 'credit 1060 1200.00'), (120000, '1100 client:x', 'client:x')):
            with self.subTest(other=other, cents=cents):
                x = self.two(fee=0)
                self.assertEqual(set(self.unclear(x, self.hand(x, 'txn_1', cents, other), ['txn_1-2'], says, 'txn_1: debit 1060 1200.00 and credit 1100 client:a 1200.00')), {'txn_1-2', 'txn_2', f'je-{x.n}'})
        x = self.two(fee=0)  # not on 1060 at all
        entry = self.hand(x, 'txn_1', 120000, '1100 client:a', mine='1010')
        self.unclear(x, entry, ['txn_1-2'], 'debit 1010 1200.00')
        self.hand(x, 'txn_1-2', other='1100 client:a')
        self.assertEqual(set(self.missing(x)), {'txn_2'})

    def test_without_a_name_to_a_client_who_has_no_such_line(self):
        x = self.two(fee=0)
        self.unclear(x, self.hand(x, 'mine-1', other='1100 client:c'), ['txn_1', 'txn_2'], 'only another line is missing')
        x = self.two(fee=0)
        self.hand(x, 'mine-1', 70000)  # of no line's sum: as before, it is for nothing at Stripe
        self.assertEqual(set(self.missing(x, disagree=[70000])), {'txn_1', 'txn_2'})

    def test_both_booked_twice(self):
        """The second entry of a name goes to nobody else."""
        x = self.two(('b', 'b'), 0)
        self.hand(x, 'txn_1')
        self.hand(x, 'txn_1-2')
        self.assertEqual(set(self.missing(x)), {'txn_2', f'je-{x.n}'})

    def test_a_name_with_a_typing_error(self):
        """No line is called so: by its facts."""
        x = self.two(fee=0)
        self.hand(x, 'txn_22')
        self.assertEqual(set(self.missing(x)), {'txn_1'})

    def test_a_name_is_read_strictly(self):
        x = self.two(('b', 'b'), 500)
        for n in range(3, 24):
            x.txn(-1, 0, None, 'stripe_fee')
        line = {'id': 'txn_2', 'fee': False}
        self.assertEqual([r.next_name(line, used) for used in (set(), {'txn_2'}, {'txn_2', 'txn_2-2', 'txn_2-4'}, {'txn_22', 'txn_2-fee', 'txn_2-02'}, {'txn_2-2'})], ['txn_2', 'txn_2-2', 'txn_2-3', 'txn_2', 'txn_2'])
        for name, line in (('txn_2', 'txn_2'), ('txn_2-2', 'txn_2'), ('txn_2-10', 'txn_2'), ('txn_2-fee-3', 'txn_2-fee'), ('txn_22-2', 'txn_22'), ('txn_2-1', 'txn_2-1'), ('txn_2-02', 'txn_2-02'), ('txn_2-x', 'txn_2-x'), ('txn_2-2-2', 'txn_2-2'), ('', '')):
            self.assertEqual(r.bare_name(name), line)
        self.hand(x, 'txn_22', -1, '5020')
        got = self.missing(x)
        self.assertEqual(({'txn_2', 'txn_2-fee', 'txn_1'} <= set(got), 'txn_22' in got), (True, False))

    def test_the_name_of_a_line_that_is_not_missing(self):
        """Finance has booked it. Such an entry goes to no other line, with the fee as with the payment."""
        for name, cents, other in (('txn_1', 120000, '1100 client:b'), ('txn_1-fee', -500, '5020')):
            x = self.two(('b', 'b'))
            x.book('F13|pi_a', 120000)
            x.book('F13f|pi_a', -500, '5020')
            entry = self.hand(x, name, cents, other)
            got = self.missing(x)
            self.assertEqual((set(got), got[entry]['do'].startswith(f'the entry {entry} (request_id {name}) is')), ({'txn_2', 'txn_2-fee', entry}, True))

    def test_what_no_hand_has_to_book_is_no_part_of_one_entry(self):
        """Two refunds whose events can still come, and the sum of both; and two entries with a name of their line, and the sum of it."""
        x = self.two(('b', 'b'), 0)
        for n in 'ab':
            x.book(f'F13|pi_{n}', 120000)
            x.refund(n, 100 if n == 'a' else 200, book=False)
        self.hand(x, 'mine-1', -300)
        self.assertEqual(set(self.missing(x, disagree=[-300])), {'txn_3', 'txn_4'})
        x = self.two(fee=0)
        for name, cents in (('txn_2', 100000), ('txn_2-2', 20000)):
            self.hand(x, name, cents)
        self.assertEqual(len(self.missing(x)), 4)

    def test_a_payment_and_its_fee_in_one_entry(self):
        x = self.two()
        both = {'1100 client:b': -120000, '5020': 500}
        self.hand(x, 'mine-1', 119500, both)
        self.assertEqual(set(self.missing(x)), {'txn_1', 'txn_1-fee'})
        x = self.two(('b', 'b'))
        entry = self.hand(x, 'mine-1', 119500, both)
        self.assertIn('more than one would fit', self.missing(x)[entry]['do'])
        self.hand(x, 'mine-2', 119500, both)  # each by itself fits two
        self.assertEqual(len(self.missing(x)), 6)
        x = self.two(fee=0)  # the sum is right, and a part went elsewhere
        entry = self.hand(x, 'txn_2', 120000, {'1100 client:b': -115000, '4110': -5000})
        self.unclear(x, entry, ['txn_2-2'], 'credit 1100 client:b 1150.00, credit 4110 50.00')

    def test_one_entry_for_some_of_many(self):
        x = Company(1)
        for cents in (-100, -200, -300, -700):
            x.txn(cents, 0, None, 'stripe_fee')
        entry = self.hand(x, 'mine-1', -900, '5020')
        self.assertEqual(set(self.missing(x)), {'txn_2', 'txn_4'})
        self.hand(x, 'mine-2', 900, '5020', reverses=entry)
        entry = self.hand(x, 'mine-3', -1000, '5020')  # 300 and 700, or 100, 200 and 700
        self.unclear(x, entry, ['txn_4', 'txn_5'])

    def test_two_entries_that_are_not_each_other(self):
        """The same sum there and back, but of two clients: that is nothing at Stripe and something in the books. And one that takes the other back without saying so."""
        x = self.two(fee=0)
        self.hand(x, 'mine-1', 70000, '1100 client:a')
        self.hand(x, 'mine-2', -70000, '1100 client:b')
        self.missing(x, disagree=[70000, -70000])
        x = self.two(fee=0)
        self.hand(x, 'txn_1', other='1100 client:a')
        self.hand(x, 'mine-2', -120000, '1100 client:b')
        self.assertEqual(set(self.missing(x, disagree=[-120000])), {'txn_2'})
        x = self.two(fee=0)
        self.hand(x, 'txn_1', other='1100 client:a')
        self.hand(x, 'mine-2', -120000, '1100 client:a')
        self.assertEqual(set(self.missing(x)), {'txn_1-2', 'txn_2'})

    def test_two_entries_and_three_lines(self):
        """The first one is older than two of them, so it is sure; the second is not."""
        x = Company(1)
        for n in (1, 2):
            for _ in range(n):
                x.txn(-500, 0, None, 'stripe_fee')
            x.at += 3600
            entry = self.hand(x, f'mine-{n}', -500, '5020')
            x.at += 3600
        self.assertEqual(set(self.missing(x)), {'txn_3', 'txn_4', entry})

    def test_a_client_whom_the_books_do_not_know(self):
        x = Company(1)
        x.pay('late', 120000, 0, book=False)
        x.at += 40 * DAY
        self.assertIn(advice.WHOSE, self.missing(x)['txn_2']['do'])
        entry = self.hand(x, 'txn_2', 120000, '5020')
        self.unclear(x, entry, ['txn_2-2'])
        self.hand(x, 'txn_2-2')
        self.assertEqual(set(self.missing(x, disagree=[120000])), set())  # booked right before the wrong one was taken back: now that one is for nothing

    def test_what_is_on_its_way_says_wait_all_the_same(self):
        x = Company(2)
        for n in (1, 2):
            x.payout(700, book=False, status='in_transit', name=f'po_{n}')
        entry = self.hand(x, 'mine-1', -700, '1010')
        self.assertEqual(set(self.missing_(x)), {entry})
        self.assertEqual({w['do'] for w in x.report()['on_its_way']}, {advice.BOOK_NOTHING})
        x = Company(1)
        x.payout(700, book=False, status='in_transit')
        x.txns['txn_2'].update(fee=7, net=-707)
        self.hand(x, 'txn_2-fee', -7, '5020')
        self.assertEqual([(w['fee'], w['differs']) for w in x.report()['on_its_way']], [(False, -700), (True, 0)])
        self.hand(x, 'mine-3', 7, '5020')  # taken back without saying so
        self.assertEqual([d['booked_cents'] for d in x.report(r.SHOW)['disagree']], [7])

    def missing_(self, x):
        return {m['id']: m for m in x.report()['missing']}

    def test_the_entry_that_stands_is_the_one_to_take_back(self):
        """Taken back, and that taken back again: the last one is what Finance can turn round now."""
        x = self.two(fee=0)
        first = self.hand(x, 'txn_1')
        back = self.hand(x, 'mine-1', -120000, reverses=first)
        last = self.hand(x, 'mine-2', reverses=back)
        self.assertIn(f'by a correction that reverses {last}, then', self.missing(x)[last]['do'])

    def test_what_came_and_went_names_nothing_that_nobody_can_read(self):
        x = self.two(fee=0)
        x.charges['ch_a'].update(status='failed', failure_balance_transaction=x.txn(-120000, 0, 'ch_a', 'payment_failure_refund'))
        self.assertEqual(set(self.missing(x)), {'txn_2'})
        self.assertEqual(len(x.report()['came_and_went']), 2)

    def test_all_that_is_older_has_a_name_too(self):
        x = self.two()
        x.at -= 90 * DAY
        x.txn(700, 0, None, 'other')
        x.at += 90 * DAY
        (name, m), = [(n, m) for n, m in self.missing(x).items() if m['type'] == r.OLD_ONES]
        self.assertEqual(name, m['id'])
        entry = self.hand(x, name, 120000)  # with this name and the facts of another line
        self.assertEqual(self.missing(x)[entry]['type'], 'by hand, and not clear')
        self.assertIn('txn_2', self.missing(x))
        self.hand(x, name + '-2', 700, {'3000': -500, '5020': -200})
        self.assertNotIn(r.OLD_ONES, [m['type'] for m in self.missing(x).values()])


class WhoseRefundIsIt(Any):
    """Item 7 of round 19a (checker 22 on 5fe1b882): Stripe may leave payment_intent empty in a refund or a dispute."""
    ONE = 'fin-inv-' + 'A' * 26

    def one(self, kind, heard=True, under_way=False):
        """Paid by our page, and then a refund or a dispute. -> (the business, its row at Stripe)"""
        x = Company(1)
        x.put('invoices', self.ONE, client_id='a', status='paid')
        x.put('receipts', 'rct_a', invoice_id=self.ONE, status='matched', stripe={'payment_intent': 'pi_a'})
        x.put('stripe_sessions', 'cs_a', invoice_id=self.ONE, status='complete', payment_intent='pi_a')
        x.pay('a', 150000, 500, book=False)
        x.book('F13|pi_a', 150000)
        x.book('F13f|pi_a', -500, '5020')
        x.sessions['cs_a'] = {'id': 'cs_a', 'client_reference_id': self.ONE, 'status': 'complete', 'payment_intent': 'pi_a', 'amount_total': 150000, 'created': x.at, 'expires_at': x.at}
        x.at += 7200
        if kind == 'refunds':
            name = x.refund('a', 150000, book=heard)
            x.charges['ch_a']['amount_refunded'] = 150000
            if under_way:
                x.txns.popitem()
                x.refunds[name].update(balance_transaction=None, status='pending')
        else:
            name = 'du_a'
            x.dispute('a', 150000, book=heard)
            x.charges['ch_a']['disputed'] = True
        return x, getattr(x, kind)[name]

    def claims(self, x, kind, row):
        """Only the charge says that it is its own."""
        real = x.answer
        x.answer = lambda path, q: {'object': 'list', 'data': [row] if q['charge'] == 'ch_a' else [], 'has_more': False} if path == '/v1/' + kind and 'charge' in q else real(path, q)

    def test_it_is_found_through_its_charge(self):
        """The report is the very same as with its name, whether Finance has heard of it or not: what is missing, and who is held."""
        for kind in ('refunds', 'disputes'):
            for heard in (True, False):
                for without in (('payment_intent',), ('payment_intent', 'charge')):
                    with self.subTest(kind=kind, heard=heard, without=without):
                        x, row = self.one(kind, heard)
                        whole = x.report()
                        if not heard:
                            self.assertTrue(self.ONE in r.door(whole)['names'] or self.ONE in whole['unheard'])
                        row.update(dict.fromkeys(without))
                        if len(without) == 2:
                            self.claims(x, kind, row)
                        got = x.report()
                        self.assertEqual({k: v for k, v in got.items() if k != 'log_end'}, {k: v for k, v in whole.items() if k != 'log_end'})
                        self.assertEqual(row['payment_intent'], None)  # what Stripe said is not written over

    def test_one_that_came_back_is_found_too(self):
        """Checker 22 on 41f66c58: its money is with us again, so its charge says that nothing was given back. It is asked all the same."""
        x, row = self.one('refunds')
        row.update(status='failed', failure_balance_transaction=x.txn(150000, 0, row['id'], 'refund_failure'))
        x.charges['ch_a']['amount_refunded'] = 0
        whole = x.report()
        row.update(payment_intent=None, charge=None)
        self.claims(x, 'refunds', row)
        self.assertEqual({k: v for k, v in x.report().items() if k != 'log_end'}, {k: v for k, v in whole.items() if k != 'log_end'})

    def test_how_often_stripe_is_asked(self):
        """The largest store that may be allowed (8 MiB, capacity_policy.parse) holds about 500 paid invoices: 91 KB, and 16 KB for each (INTERFACE, item 97). Nobody claims a refund and a dispute, and the lists are read three times:
        if each answer takes a whole second, it still ends while the command waits (4 * SILENCE, recovery_operator.ask). And it stops at the owner, the newest first."""
        paid = (8192 - 91) // 16
        x = Company(1)
        for n in range(paid):
            x.pay(f'n{n}', 20000, 0, book=False)
            x.at += 60
        x.charges['ch_declined'] = {**x.charges['ch_n0'], 'id': 'ch_declined', 'payment_intent': 'pi_declined', 'status': 'failed', 'balance_transaction': None}  # no money, so nothing to give back
        x.refund('n9', 100, book=False)
        x.dispute('n9', 100, book=False)
        rows = [*x.refunds.values(), *x.disputes.values()]
        for row in rows:
            row.update(payment_intent=None, charge=None)
        asked, real = [], x.call
        x.call = lambda method, path, query=None: asked.append((path, dict(query or ()).get('charge'))) or real(method, path, query)
        answer = x.answer
        x.answer = lambda path, q: {**answer(path, q), 'pending': [{'amount': 1, 'currency': 'usd'}]} if path == '/v1/balance' and asked.count((path, None)) in (2, 3) else answer(path, q)  # the first two readings do not add up
        self.refuses('names neither', x.report)
        of_charges = [a for a in asked if a[1]]
        self.assertEqual((len(of_charges), len(set(of_charges))), (2 * (paid + 1), 2 * (paid + 1)))  # each once for each kind, in all three readings together
        self.assertEqual(asked.count(('/v1/balance_transactions', None)), 3 * -(-len(x.txns) // r.ROWS))
        self.assertLess(len(asked), 4 * SILENCE)
        del asked[:]
        x.answer = lambda path, q: {'object': 'list', 'data': [row for row in rows if path.endswith(row['id'][:2] == 're' and 'refunds' or 'disputes')] if q['charge'] == f'ch_n{paid - 3}' else [], 'has_more': False} if 'charge' in q else answer(path, q)
        x.stripe()
        self.assertEqual(len([a for a in asked if a[1]]), 2 * 3)

    def test_what_the_first_reading_found_is_known_in_the_second(self):
        """And what comes in between is asked for too. The charge is a bank debit that bounced: it had money."""
        for another in (False, True):
            x, row = self.one('refunds')
            x.charges['ch_a'].update(status='failed', failure_balance_transaction=x.txn(-150000, 0, 'ch_a', 'payment_failure_refund'))
            row.update(payment_intent=None, charge=None)
            real, readings, mine = x.answer, [], [row]

            def answer(path, q):
                if path == '/v1/refunds' and 'charge' in q:
                    return {'object': 'list', 'data': mine if q['charge'] == 'ch_a' else [], 'has_more': False}
                if path == '/v1/balance_transactions':
                    readings.append(1)
                    if len(readings) == 2 and another:
                        x.refunds['re_2'] = {**row, 'id': 're_2', 'balance_transaction': None, 'status': 'pending'}
                        mine.append(x.refunds['re_2'])
                said = real(path, q)
                return {**said, 'pending': [{'amount': 1, 'currency': 'usd'}]} if path == '/v1/balance' and len(readings) == 1 else said
            x.answer = answer
            self.assertEqual([(f['id'], f['payment_intent']) for f in x.stripe().refunds.values()], [(row['id'], 'pi_a'), ('re_2', 'pi_a')][:1 + another])
            self.assertEqual(len(readings), 2)

    def test_one_of_two_refunds_is_without_names(self):
        x, row = self.one('refunds')
        x.refunds['re_2'] = {**row, 'id': 're_2', 'balance_transaction': None, 'status': 'canceled'}
        whole = x.report()
        row.update(payment_intent=None, charge=None)
        real, both = x.answer, [x.refunds['re_2'], row]
        x.answer = lambda path, q: {'object': 'list', 'data': both if q['charge'] == 'ch_a' else [], 'has_more': False} if path == '/v1/refunds' and 'charge' in q else real(path, q)
        self.assertEqual(x.report()['missing'], whole['missing'])

    def test_one_that_was_made_while_the_lists_were_read(self):
        """No list shows it, only its charge; and it names nobody."""
        for without in (('payment_intent',), ('payment_intent', 'charge')):
            x, row = self.one('refunds', False, under_way=True)
            row.update(dict.fromkeys(without), created=int(time.time()))
            x.hidden = {row['id']}
            self.claims(x, 'refunds', row)
            self.assertEqual([(w['id'], w['whose'], w['payment']) for w in x.report()['on_its_way']], [(row['id'], 'pi_a', 'pi_a')])

    def test_its_charge_is_not_listed(self):
        """It names a charge that the list left out: then the list is short, as ever."""
        x, row = self.one('refunds')
        row['payment_intent'] = None
        x.hidden = {'ch_a'}
        self.refuses('is short', x.report)

    def test_neither_name_and_nobody_knows_it(self):
        """In plain words, and never as whole."""
        for kind, under_way in (('refunds', False), ('refunds', True), ('disputes', False)):
            x, row = self.one(kind, under_way=under_way)
            row.update(payment_intent=None, charge=None)
            x.charges['ch_a'].pop('amount_refunded', None)  # nothing says whose it is
            exc = self.refuses('^a refund or a dispute of Stripe names neither its payment nor a charge that Stripe knows', x.report)
            self.assertEqual((exc.names, after_recovery.reason(exc)), ([row['id']], advice.NEWS))
            row['charge'] = 'ch_nobody'  # Stripe says 404 to it
            self.refuses('names neither', x.report)
        x, row = self.one('refunds')  # it came back, but its money has moved
        row.update(payment_intent=None, charge=None, status='failed', failure_balance_transaction=x.txn(150000, 0, row['id'], 'refund_failure'))
        x.charges['ch_a'].pop('amount_refunded')
        self.refuses('names neither', x.report)

    def test_an_old_one_that_nobody_can_name_stops_nothing(self):
        x = Company(1)
        for kind in ('refunds', 'disputes'):
            x.at -= 90 * DAY
            x.pay('old' + kind, 20000, 0, book=False)
            if kind == 'refunds':
                row = x.refunds[x.refund('old' + kind, 20000, book=False)]
            else:
                x.dispute('old' + kind, 20000, 'lost', book=False)
                row = x.disputes['du_old' + kind]
            row.update(payment_intent=None, charge=None)
            x.at += 90 * DAY
        got = x.report()
        self.assertEqual(([(m['type'], m['cents']) for m in got['missing']], got['disagree'], got['older_than_finance']['lines']), ([(r.OLD_ONES, -1500)], [], 5))

    def test_one_that_never_moved_money_stops_nothing(self):
        x = Company(1)
        x.refunds['re_x'] = {'id': 're_x', 'payment_intent': None, 'charge': None, 'balance_transaction': None, 'failure_balance_transaction': None, 'status': 'canceled', 'amount': 5, 'created': x.at}
        x.disputes['du_x'] = {'id': 'du_x', 'payment_intent': None, 'charge': None, 'status': 'warning_closed', 'balance_transactions': [], 'created': x.at}
        x.put('stripe_disputes', 'du_x', status='warning_closed', finalized=True)
        self.assertEqual((x.report()['missing'], x.report()['disagree']), ([], []))
        x.refunds['re_x']['status'] = 'pending'
        self.refuses('names neither', x.report)


class EveryCondition(Any):
    """R41-CF-4: what the mutants of devtools' sweep over the comparison asked for."""

    def hand(self, x, cents, other='5020'):
        return x.book(f'corr|{x.n}', cents, other, memo='correction')

    def test_which_rows_the_books_lack(self):
        for rows, total, lacking in (([10, -5, -3, -2], 5, [2, 3]), ([-5, -3, 3], 0, [0, 1, 2]), ([10, -3, -4, -3], 4, [2, 3][:0] or [2]), ([-5], -5, []), ([-5], -4, None)):
            got = r.lacks(list(enumerate(rows)), total)
            self.assertEqual(got if got is None else [n for n, _ in got], lacking, rows)

    def test_an_entry_goes_to_what_nobody_else_books(self):
        x = Company(1)
        x.payout(1000, book=False, name='po_way', status='in_transit')
        x.payout(1000, book=False)
        x.at += DAY
        x.txn(-1000, 0, None, 'stripe_fee')
        for n, (left, to) in enumerate(((['txn_2', 'txn_3'], '5020'), (['txn_2'], '1010'))):
            self.hand(x, -1000, to) if not n else x.book('corr|txn_3', -1000, to, memo='correction')
            got = x.report()
            self.assertEqual([i for i in ('txn_2', 'txn_3', 'txn_4') if i in {m['id'] for m in (*got['missing'], *got['on_its_way'])}], left)
        self.assertEqual([w['differs'] for w in got['on_its_way']], [-1000])  # the one on its way comes last

    def test_one_entry_for_several_and_one_for_nothing(self):
        x = Company(1)
        for _ in range(2):
            x.txn(-1000, 0, None, 'stripe_fee')
        self.hand(x, -2000)
        self.hand(x, 300)
        got = self.refuses('disagree', x.report).report
        self.assertEqual((got['missing'], [d['booked_cents'] for d in got['disagree']]), ([], [300]))

    def test_one_entry_for_an_open_dispute_with_its_fee(self):
        x = Company(1)
        x.dispute('c0', 30000, book=False)
        x.at += 30 * DAY
        entry = self.hand(x, -31500, {'1300': 30000, '5030': 1500})
        got = x.report()
        self.assertEqual(([(m['type'], m['id']) for m in got['missing']], got['disagree'], [w['differs'] for w in got['on_its_way']]), ([('by hand, and on its way', entry)], [], [0, 0]))

    def test_what_else_an_entry_could_be_for(self):
        x = Company(1)
        for cents in (-1000, -1000, -700):
            x.txn(cents, 0, None, 'stripe_fee')
        entry = self.hand(x, -1000)
        x.at += DAY
        x.txn(-1000, 0, None, 'stripe_fee')
        got = x.report()
        self.assertEqual([(m['id'], m.get('perhaps_booked_by')) for m in got['missing']], [('txn_2', [entry]), ('txn_3', [entry]), ('txn_4', None), (entry, None), ('txn_5', None)])

    def test_loose_refunds(self):
        def loose(x, n, cents, status, **more):
            x.refunds[f're_w{n}'] = {'id': f're_w{n}', 'payment_intent': 'pi_c0', 'balance_transaction': None, 'failure_balance_transaction': None, 'amount': cents, 'created': x.at + n, 'status': status, **more}
        x = Company(1)  # the fewest: the line is booked, and the one that waits was not heard of
        x.refund('c0', 1000, book=False)
        x.book('F7r|pi_c0|10.00', -1000)
        loose(x, 1, 1000, 'pending')
        self.assertEqual(([m['id'] for m in x.report()['missing']], [w['differs'] for w in x.report()['on_its_way']]), ([], [0]))
        x = Company(1)  # a line with a fee of its own counts it once
        x.refund('c0', 1000)
        x.txns['txn_2'].update(fee=5, net=-1005)
        loose(x, 1, 700, 'pending')
        self.assertEqual(([m['cents'] for m in x.report()['missing']], len(x.report()['on_its_way'])), ([-5], 1))
        for status, heard, says in (('succeeded', True, [500]), ('succeeded', False, []), (None, True, [500]), ('requires_action', False, [0])):
            x = Company(1)
            loose(x, 1, 500, status)
            if heard:
                x.book('F7r|pi_c0|5.00', -500)
            self.assertEqual(([w['differs'] for w in x.report()['on_its_way']], x.report()['missing']), (says, []))
        x = Company(1)  # very many: only by their time
        for n in range(34):
            loose(x, n, 100 + n, 'pending')
        x.book('F7r|pi_c0|3.03', -303)
        self.assertEqual([w['differs'] for w in x.report()['on_its_way']][:5], [100, 101, 102, 0, 0])
        x.book('F7r|pi_c0|3.04', -1)
        self.refuses('disagree', x.report)
        x = Company(1)  # one that has its line explains no more than its line
        x.refund('c0', 1000, book=False)
        x.book('F7r|pi_c0|20.00', -2000)
        self.assertEqual([d['booked_cents'] for d in self.refuses('disagree', x.report).report['disagree']], [-2000])
        x = Company(1)
        loose(x, 1, 500, 'failed')
        x.book('F7r|pi_c0|5.00', -500)
        x.hears('refund.created', 're_w1')
        self.assertEqual([m['by'] for m in x.report()['missing']], ['event'])
        x.hears('refund.failed', 're_other')
        self.assertEqual([m['by'] for m in x.report()['missing']], ['event'])
        x.hears('refund.failed', 're_w1')
        self.assertEqual([m['by'] for m in x.report()['missing']], ['hand'])

    def test_a_charge_without_a_payment_intent(self):
        x = Company(1)
        for name in ('a', 'b'):
            x.pay(name, 1000, 0, book=False)
            x.charges['ch_' + name]['payment_intent'] = None
        x.refund('a', 100, book=False)
        x.refunds['re_1'].update(payment_intent=None, charge='ch_a')
        x.refunds['re_w'] = {**x.refunds['re_1'], 'id': 're_w', 'balance_transaction': None, 'status': 'pending'}
        x.charges['ch_w'] = {**x.charges['ch_b'], 'id': 'ch_w', 'status': 'pending', 'balance_transaction': None}
        for named in (True, False):
            if not named:
                x.charges['ch_b']['balance_transaction'] = x.refunds['re_1']['balance_transaction'] = None
                x.refunds['re_1']['status'] = 'failed'
            got = x.report()
            self.assertEqual(([(m['whose'], m['cents']) for m in got['missing']], [(w['whose'], w['id'], w['payment']) for w in got['on_its_way']]), ([('ch_a', 1000), ('ch_b', 1000), ('ch_a', -100)], [('ch_a', 're_w', 'ch_a'), ('ch_w', 'ch_w', None)]))

    def test_an_object_that_does_not_name_its_line(self):
        x = Company(1)
        x.dispute('c0', 100, book=False)
        x.disputes['du_c0'].update(balance_transactions=[], status='won')
        x.put('stripe_disputes', 'du_c0', status='won')
        x.txn(-7, 0, 'ch_c0', 'stripe_fee')  # it names a charge and is no payment
        got = x.report()
        self.assertEqual(([(m['what'], m['whose'], m['by']) for m in got['missing']], got['disagree']), ([('dispute', 'du_c0', 'event'), ('dispute', 'du_c0', 'event'), ('other', 'txn_3', 'hand')], []))
        x = Company(1)  # it was read a moment too early: read again
        real, asked = x.answer, []

        def answer(path, q):
            asked.append(path)
            said = real(path, q)
            return {**said, 'data': [{**c, 'balance_transaction': None} for c in said['data']]} if path == '/v1/charges' and asked.count(path) == 1 else said
        x.answer = answer
        x.report()
        self.assertEqual(asked.count('/v1/charges'), 2)

    def test_lines_in_another_currency(self):
        x = Company(1)
        for more in ({'net': 3}, {'source': 'ch_gone'}):
            x.txns[x.txn(50, 0, None, 'charge')].update(currency='eur', **more)
        real = x.answer
        x.answer = lambda path, q: {'livemode': False, 'available': [{'amount': 149500, 'currency': 'usd'}, {'amount': 0, 'currency': 'eur'}], 'pending': []} if path == '/v1/balance' else real(path, q)
        got = x.report()
        self.assertEqual((got['missing'], got['stripe_balance_cents']), ([], 149500))

    def test_a_line_in_another_form(self):
        for more in ({'amount': 10.0, 'net': 10.0}, {'fee': 0.0, 'net': 10}):
            x = Company(1)
            x.txns[x.txn(10, 0, None, 'other')].update(more)
            self.refuses('another form', x.stripe)

    def test_a_question_without_an_answer_is_no_no(self):
        x = Company(1)
        x.put('stripe_disputes', 'du_gone', status='won')
        real = x.call
        x.call = lambda method, path, query=None: ('error', 'deadline', None) if path == '/v1/disputes/du_gone' else real(method, path, query)
        self.refuses('Stripe was not read', x.report)

    def test_what_finance_has_heard(self):
        """Of this very thing, after its line came."""
        x = Company(2)
        x.hears('payment_intent.payment_failed', 'pi_late', 'payment_requires_payment_method')
        x.pay('late', book=False)
        x.refund('c0', 100, book=False)
        x.hears('payment_intent.succeeded', 'pi_c0')
        x.hears('charge.succeeded', 'ch_c1')
        x.hears('charge.refunded', 'ch_c1')
        x.refund('c1', 100)
        x.hears('refund.updated', 're_2')
        self.assertEqual({m['whose']: m['by'] for m in x.report()['missing']}, {'pi_late': 'event', 'pi_c0': 'event'})
        x.hears('refund.updated', 're_1')
        x.hears('charge.succeeded', 'ch_late')
        self.assertEqual({m['whose']: m['by'] for m in x.report()['missing']}, {'pi_late': 'hand', 'pi_c0': 'hand'})
        x = Company(1)
        x.dispute('c0', 100, book=False)
        x.at += 30 * DAY
        x.hears('charge.dispute.updated', 'du_c0')  # it had its chance: waiting brings nothing
        self.assertEqual([m['by'] for m in x.report()['missing']], ['hand', 'hand'])
        x = Company(1)
        x.payout(-500, book=False)
        x.hears('payout.paid', 'po_1')
        self.assertIn('no event brings it any more', x.report()['missing'][0]['do'])

    def test_only_an_event_that_could_have_booked_the_line_counts(self):
        """R42-SPL-1: a card is declined, another one is taken within the minute, and the backup lies between. The event of the payment can still come."""
        def way(line, *heard, later=0):
            """What the report says of the last line of Stripe if Finance has handled these events."""
            x = Company(1)
            x.pay('p', book=line in ('refund', 'back', 'failed', 'dispute', 'won'))
            if line in ('refund', 'back'):
                x.refund('p', 100, book=line == 'back')
            if line == 'back':
                x.refunds['re_1'].update(status='failed', failure_balance_transaction=x.txn(100, 0, 're_1', 'refund_failure'))
            if line == 'failed':
                x.charges['ch_p'].update(status='failed', failure_balance_transaction=x.txn(-150000, 400, 'ch_p', 'payment_failure_refund'))
            if line in ('dispute', 'won'):
                x.dispute('p', 100, book=line == 'won')
            if line == 'won':
                x.disputes['du_p']['balance_transactions'].append(x.txn(100, -1500, 'du_p', 'adjustment'))
            if line == 'payout':
                x.pay('q')
                x.payout(10, book=False)
            x.at += later
            for kind, thing, *status in heard:
                x.hears(kind, thing, *status)
            last = {'payment': 'pi_p', 'payout': 'po_1', 'dispute': 'du_p', 'won': 'du_p'}.get(line, 'pi_p')
            return {m['by'] for m in x.report()['missing'] if m['whose'] == last}
        declined = [('payment_intent.payment_failed', 'pi_p', 'payment_requires_payment_method'), ('charge.failed', 'ch_before', 'payment_requires_payment_method'), ('payment_intent.created', 'pi_p', 'payment_requires_payment_method')]
        for later in (0, 59, 100000):  # no time changes what an event is about
            for line, no, yes in (('payment', [*declined, ('payment_intent.processing', 'pi_p', 'payment_processing'), ('payment_intent.succeeded', 'pi_p', 'unknown_payment'), ('payment_intent.succeeded', 'pi_c0', 'matched')],
                                   [('payment_intent.succeeded', 'pi_p', 'currency_mismatch_break'), ('charge.succeeded', 'ch_p', 'payment_already_booked')]),
                                  ('failed', [*declined, ('payment_intent.succeeded', 'pi_p', 'matched')], [('charge.failed', 'ch_p', 'payment_failure_already_booked')]),
                                  ('back', [('charge.refunded', 'ch_p', 'refund_booked'), ('refund.updated', 're_1', 'payment_already_booked'), ('refund.failed', 're_2', 'x')], [('refund.failed', 're_1', 'refund_reversal_break')]),
                                  ('payout', [('payout.created', 'po_1', 'payout_in_transit'), ('payout.paid', 'po_2', 'payout_paid')], [('payout.paid', 'po_1', 'payout_paid')])):
                for event in no:
                    self.assertEqual(way(line, event, later=later), {'event'}, (line, event, later))
                self.assertEqual(way(line, *no, later=later), {'event'})
                for event in yes:
                    self.assertEqual(way(line, *no, event, later=later), {'hand'}, (line, event, later))
        self.assertEqual([way('dispute', ('charge.dispute.' + k, 'du_p')) for k in ('created', 'funds_reinstated', 'funds_withdrawn')], [{'event'}, {'event'}, {'hand'}])
        self.assertEqual([way('won', ('charge.dispute.' + k, 'du_p')) for k in ('funds_withdrawn', 'funds_reinstated')], [{'event'}, {'hand'}])
        self.assertEqual([way('dispute', ('charge.dispute.updated', 'du_p'), later=n) for n in (r.CLOCKS - 1, r.CLOCKS)], [{'event'}, {'hand'}])
        self.assertEqual([way('refund', e) for e in (('refund.created', 're_1'), ('refund.created', 're_0'), ('charge.refunded', 'ch_p'), ('charge.refunded', 'ch_c0'))], [{'hand'}, {'event'}, {'hand'}, {'event'}])

    def test_the_event_of_one_refund_is_not_that_of_the_next(self):
        """Two of one payment in one second: charge.refunded names only the charge."""
        x = Company(1)
        x.refund('c0', 100)
        x.refund('c0', 200, book=False)
        x.hears('charge.refunded', 'ch_c0', 'refund_booked')
        self.assertEqual([m['by'] for m in x.report()['missing']], ['event'])
        x.hears('charge.refunded', 'ch_c0', 'payment_already_booked')
        self.assertEqual([m['by'] for m in x.report()['missing']], ['hand'])

    def test_what_finance_writes_down_of_an_event(self):
        """Read in its own code: each outcome that NOT_YET takes for one that could book nothing, and each other one."""
        code = (_runtime_path.REPOSITORY / 'services/finance-py/src/svc_stripe.py').read_text()
        said = set(re.findall(r'return (?:self\._stripe_refund\([^)]*\) or )?f?"([a-z_{}.]+)"', code)) | set(re.findall(r'status = f?"([a-z_{}.]+)"', code))
        not_yet = {t for t in said if re.fullmatch(r.NOT_YET, t)}
        self.assertEqual(not_yet, {'payment_{p.status}', 'unknown_payment', 'unknown_session', 'unknown_session_break', 'unknown_dispute', 'unknown_payout', 'ignored_other_mode', 'ignored_type'})
        self.assertLessEqual({'payment_already_booked', 'payment_failed_after_success', 'payment_failure_already_booked', 'currency_mismatch_break', 'dispute_anomaly_break', 'matched', 'unapplied', 'payout_{po.status}'}, said - not_yet)

    def test_a_charge_without_a_payment_intent(self):
        """The checker's fault 3: Finance ignores its events for good, so none is asked for, at any age."""
        for days in (0, 40):
            x = Company(1)
            x.pay('n', book=False)
            x.charges['ch_n']['payment_intent'] = None
            x.at += days * DAY
            self.assertEqual([(m['whose'], m['by']) for m in x.report()['missing']], [('ch_n', 'hand')] * 2)
            x.hears('charge.succeeded', 'ch_n', 'ignored_no_payment')
            self.assertEqual([m['by'] for m in x.report()['missing']], ['hand'] * 2)

    def test_what_is_older_than_finance_whatever_its_state(self):
        """R42-REV-1: an older payout that was still on its way fell out of the one sum, and the one entry for it fitted nothing."""
        x = Company()
        x.at -= 40 * DAY
        x.txn(5000, 0, None, 'other')
        x.payout(3000, book=False, status='in_transit')
        x.at = START
        x.write('lease', [])
        got = x.report()
        self.assertEqual(([(m['type'], m['cents'], m['by']) for m in got['missing']], got['on_its_way']), ([('older than Finance', 2000, 'hand')], []))
        x.book('corr|1', 2000, '5020', memo='correction')
        for state in ('in_transit', 'paid'):
            x.payouts['po_1']['status'] = state
            got = x.report()
            self.assertEqual((got['missing'], got['on_its_way'], got['disagree'], len(got['by_hand'])), ([], [], [], 1))
        x.payout(1000, book=False, status='in_transit', name='po_2')  # a young one is on its way as ever
        self.assertEqual([w['id'] for w in x.report()['on_its_way']], ['txn_3'])

    def test_a_dispute_that_finance_has_decided(self):
        """R42-REV-2: it is larger than its payment, Finance opened a break and keeps no record of it. No event brings anything more, so none is asked for, and the yes is not refused for it."""
        x = Company(1)
        x.disputes['du_big'] = {'id': 'du_big', 'payment_intent': 'pi_c0', 'status': 'needs_response', 'balance_transactions': [], 'created': x.at}
        self.assertEqual([m['by'] for m in x.report()['missing']], ['event'])
        x.hears('charge.dispute.created', 'du_big', 'dispute_needs_response')
        self.assertEqual([m['by'] for m in x.report()['missing']], ['event'])
        x.hears('charge.dispute.created', 'du_other', 'dispute_anomaly_break')
        self.assertEqual([m['by'] for m in x.report()['missing']], ['event'])
        x.hears('charge.dispute.created', 'du_big', 'dispute_anomaly_break')
        got = x.report()
        self.assertEqual((got['missing'], [s['id'] for s in got['states']]), ([], ['du_big']))
        line = x.txn(-200000, 1500, 'du_big', 'adjustment')
        x.disputes['du_big']['balance_transactions'].append(x.txns[line])
        self.assertEqual([m['by'] for m in x.report()['missing']], ['hand', 'hand'])  # its money is to be booked, at once

    def test_a_payout_that_comes_back_after_somebody_booked_its_going(self):
        """R42-REV-5: below zero, or cancelled. Books and Stripe do not disagree: its coming back is missing."""
        for cents, state in ((-500, 'failed'), (700, 'canceled')):
            x = Company(1)
            x.payout(cents, book=False)
            x.payouts['po_1']['status'] = 'paid' if cents < 0 else 'in_transit'
            x.at += 700
            x.book('corr|1', -cents, '1010', memo='correction')
            x.at += 700
            x.txn(cents, 0, 'po_1', 'payout_failure')
            x.payouts['po_1']['status'] = state
            got = x.report()
            self.assertEqual(([(m['cents'], m['by']) for m in got['missing']], got['disagree']), ([(cents, 'hand')], []))
            self.assertNotIn('have Stripe send', got['missing'][0]['do'])
            x.book('corr|2', cents, '1010', memo='correction')
            got = x.report()
            self.assertEqual((got['missing'], got['disagree']), ([], []))
        for cents, early in ((699, False), (700, True)):  # another sum, or an entry that is older than the payout: it is not for this payout
            x = Company(1)
            if early:
                x.book('corr|1', -cents, '1010', memo='correction')
                x.at += 2 * r.CLOCKS
            x.payout(700, book=False, status='canceled')
            x.at += 700
            if not early:
                x.book('corr|1', -cents, '1010', memo='correction')
            x.txn(700, 0, 'po_1', 'payout_failure')
            got = x.report(r.SHOW)
            self.assertEqual((got['missing'], [(d['why'], d['booked_cents']) for d in got['disagree']]), ([], [('NOT_AT_STRIPE', -cents)]))
        x = Company(1)  # the sum of the payout, and no payout: a refund that nobody knows at Stripe
        x.payout(700, book=False, status='canceled')
        x.book('corr|1', -700, '1100', memo='correction')
        x.at += 700
        x.txn(700, 0, 'po_1', 'payout_failure')
        got = x.report(r.SHOW)
        self.assertEqual((got['missing'], [d['booked_cents'] for d in got['disagree']]), ([], [-700]))
        x = Company(1)  # nobody has booked anything: nothing is left of it, and nothing is missing
        x.payout(700, book=False, status='canceled')
        x.txn(700, 0, 'po_1', 'payout_failure')
        self.assertEqual((x.report()['missing'], x.report()['disagree']), ([], []))

    def test_a_dispute_in_a_state_that_nobody_knows(self):
        """R42-BLA-3: it was on its way for ever. Like every state that this program does not know: no word about the books."""
        for days in (0, 40):
            x = Company(1)
            x.dispute('c0', 100, status='charge_refunded', book=False)
            x.at += days * DAY
            self.refuses('names a state', x.report)
        for state in r.STATES['disputes']:
            x.disputes['du_c0']['status'] = state
            x.report(r.SHOW)

    def test_a_refund_that_its_list_leaves_out(self):
        """R42-BLA-4: a refund that is not paid yet has no line. The books have it, the list does not: ask Stripe, before anybody says that the books are wrong."""
        def books_have(amount_refunded=None, heard=None, there=False):
            x = Company(1)
            x.book('F7r|pi_c0|100', -100)
            if amount_refunded is not None:
                x.charges['ch_c0']['amount_refunded'] = amount_refunded
            if heard:
                x.hears('refund.created', heard)
            if there:
                x.left_out[heard] = {'id': heard, 'status': 'pending'}
            return x
        self.refuses('is short; ask again', books_have(amount_refunded=100).report)
        self.refuses('is short; ask again', books_have(heard='re_9', there=True).report)
        self.refuses('is short; ask again', books_have(heard='pyr_9', there=True).report)
        for x in (books_have(), books_have(amount_refunded=0, heard='re_9'), books_have(heard='ch_9')):
            self.refuses('books and Stripe disagree', x.report)
        x = books_have(heard='re_9')
        real = x.call
        x.call = lambda method, path, query=None: ('http', 403, None) if path == '/v1/refunds/re_9' else real(method, path, query)
        self.assertEqual(self.refuses('does not let this key read', x.report).status, 403)
        x = Company(1)  # what is listed is no reason: failed ones do not count, pending ones do
        x.refunds['re_1'] = {'id': 're_1', 'payment_intent': 'pi_c0', 'status': 'pending', 'amount': 100, 'created': x.at, 'balance_transaction': None}
        x.charges['ch_c0']['amount_refunded'] = 100
        x.book('F7r|pi_c0|70', -70)
        self.refuses('books and Stripe disagree', x.report)
        x.refunds['re_1']['status'] = 'failed'
        self.refuses('is short', x.report)

    def test_one_way_for_one_payment(self):
        """R42-NEM-4: the payment by hand, for it is old, and its young refund by its event, which books the payment too: in the books twice."""
        def ways(*things, booked=False):
            x = Company(1)
            x.pay('old', book=booked)
            if 'first' in things:
                x.refund('old', 30, book=False)
            x.at += 40 * DAY
            if 'refund' in things:
                x.refund('old', 100, book=False)
            if 'dispute' in things:
                x.dispute('old', 100, book=False)
            if 'other' in things:
                x.refund('c0', 100, book=False)
            got = [m for m in x.report()['missing'] if m['payment'] == 'pi_old']
            for m in got:
                self.assertEqual(m['by'] == 'hand', 'a correction' in m['do'])
            return [m['by'] for m in got]
        self.assertEqual(ways(), ['hand'] * 2)
        self.assertEqual(ways('other'), ['hand'] * 2)
        self.assertEqual(ways('refund'), ['event'] * 3)
        self.assertEqual(ways('first', 'refund'), ['event'] * 4)
        self.assertEqual(ways('first', 'refund', booked=True), ['event'] * 2)
        self.assertEqual(ways('dispute'), ['event'] * 4)
        self.assertEqual(ways('first', 'dispute', booked=True), ['hand', 'event', 'event'])  # that event does not look at the refunds of a payment that is booked

    def test_the_log_that_a_check_has_read(self):
        """R42-SPL-2: put back, gone on without money, gone on with money."""
        x = Company(2)
        log, end = (lambda: b''.join(line + b'\n' for line in x.lines)), x.books().end
        self.assertTrue(r.still(log(), end))
        x.hears('payment_intent.created', 'pi_x')
        self.assertTrue(r.still(log(), end))
        for wrong in ('', None, '0-' + end.partition('-')[2], '-1-x', end[:-1], '9' * 9 + end[end.index('-'):]):
            self.assertFalse(r.still(log(), wrong))
        self.assertFalse(r.still(log() + b'{"data', end))
        x.pay('later')
        self.assertFalse(r.still(log(), end))
        x.lines = x.lines[:int(end.partition('-')[0]) - 1]
        self.assertFalse(r.still(log(), end))
        x.hears('payment_intent.created', 'pi_other')  # as long again, but another one
        self.assertFalse(r.still(log(), end))

    def test_the_invoices_that_nobody_is_asked_to_pay(self):
        """R42-NEM-1, item 10: what is paid, or can be paid, in a way that Finance does not know. Every state of the invoice, of the page, of the payment and of the books."""
        one = 'fin-inv-' + 'A' * 26

        def held(invoice='issued', page='complete', known=False, charge='succeeded', booked=None, back=0, by_hand=False, works=False, age=2 * r.READING, old=0, named=(), listed=True, intent=None, dispute=None, no_payment=False, refund='succeeded'):
            x = Company(1)
            x.pay('p', book=False)
            x.charges['ch_p']['status'] = charge
            if charge == 'pending':
                x.charges['ch_p']['balance_transaction'] = None
                x.txns.pop('txn_2')
            if charge is None:
                x.charges.pop('ch_p')
                x.txns.pop('txn_2')
            if charge == 'failed':
                x.charges['ch_p']['failure_balance_transaction'] = x.txn(-150000, 0, 'ch_p', 'payment_failure_refund')
            x.at += old
            if back:
                x.refunds[x.refund('p', back, book=False)]['status'] = refund
            if intent:
                x.intents['pi_p'] = intent
            if dispute:
                x.dispute('p', 150000, status=dispute, book=False)
                if dispute == 'won':
                    x.disputes['du_p']['balance_transactions'].append(x.txns[x.txn(150000, -1500, 'du_p', 'adjustment')])
            if invoice:
                x.put('invoices', one, status=invoice, client_id='acme')
            if known:
                x.put('stripe_sessions', 'cs_1', invoice_id=one, status='open')
            if booked:
                x.put('receipts', 'rct_p', status=booked, stripe={'payment_intent': 'pi_p'})
                x.book('F13u|pi_p', 150000)
                x.book('F13f|pi_p', -500, '5020')
            if by_hand:
                x.book('corr|1', 150000, '1100 client:acme')
                x.book('corr|2', -500, '5020')
            x.at += age
            if listed:
                x.sessions['cs_1'] = {'id': 'cs_1', 'client_reference_id': one, 'status': page, 'payment_intent': 'pi_p' if (charge or intent) and not no_payment else None, 'amount_total': 150000, 'created': x.at - age, 'expires_at': x.at}
            self.x = x
            books, stripe = x.books(), x.stripe()
            got = r.compare(books, stripe, 'acct_x', False, x.at, r.SHOW, named, works)
            for p in got['pages']:
                self.assertEqual((p['invoice'], p['client'], p['page']), (one, 'acme' if invoice else None, None if p['why'] in (r.LOOK, r.WAITS_ON) else 'cs_1'))
                self.assertIn('Nobody is asked to pay it' if p['page'] is None else 'nobody is asked for this money again', p['do'])
                self.assertEqual((p['lost'], 'no payment page is made for any invoice' in p['do']), (invoice is None, invoice is None))
                self.assertEqual('with its old request_id' in p['do'], invoice is None and bool(charge or intent) and not no_payment and (charge == 'pending' or intent not in (None, 'succeeded')) and not booked)
            return [p['why'] for p in got['pages']]
        for state in ('issued', 'draft'):
            self.assertEqual(held(state), ['PAID_PAGE_UNKNOWN'])
            self.assertEqual(held(state, charge='pending'), ['PAID_PAGE_UNKNOWN'])
            issued = state == 'issued'  # a draft with money is no state that this program knows a way out of
            self.assertEqual(held(state, booked='unapplied'), ['PAID_AND_UNAPPLIED' if issued else r.LOOK])
            self.assertEqual(held(state, booked='unapplied', known=True), ['PAID_AND_UNAPPLIED' if issued else r.LOOK])
            self.assertEqual(held(state, known=True, by_hand=True), ['PAID_BY_HAND' if issued else r.LOOK])
            self.assertEqual(held(state, page='open', charge=None), ['OPEN_PAGE_UNKNOWN'])
        self.assertEqual(held(None), ['PAID_INVOICE_UNKNOWN'])
        self.assertEqual(held(None, page='open', charge=None), ['OPEN_PAGE_UNKNOWN'])
        self.assertEqual(held(back=100), ['PAID_PAGE_UNKNOWN'])  # only in part
        # nothing is held
        for state in ('paid',):
            for more in ({}, {'page': 'open', 'charge': None}):
                self.assertEqual(held(state, **more), [], (state, more))
            for more in ({'booked': 'unapplied'}, {'known': True, 'by_hand': True}):  # Finance shows it paid, and no receipt of its own says by what
                self.assertEqual(held(state, **more), [r.LOOK], (state, more))
        for more in ({'known': True}, {'known': True, 'charge': 'pending'}, {'known': True, 'page': 'open', 'charge': None}, {'page': 'expired', 'charge': None}, {'charge': 'failed'}, {'back': 150000}, {'booked': 'unapplied', 'back': 150000}, {'booked': 'charged_back', 'dispute': 'lost'}, {'booked': 'returned', 'charge': 'failed'}, {'booked': 'refunded', 'back': 150000}):
            self.assertEqual(held(**more), [], more)
        self.assertEqual(held(booked='partially_refunded', back=50000, dispute='lost'), [r.LOOK])  # he has got back more than he paid
        # Finance has opened it again, and the money is with us all the same: the refund failed, the dispute was won (round 16, item 12)
        for booked in ('refunded', 'partially_refunded', 'charged_back', 'returned', 'matched'):
            for more in ({}, {'back': 150000, 'refund': 'failed'}, {'back': 150000, 'refund': 'pending'}, {'back': 50000}, {'dispute': 'won'}, {'dispute': 'needs_response'}, {'charge': 'pending'}):
                self.assertEqual((held(booked=booked, known=True, **more), held('paid', booked=booked, known=True, **more)), ([r.LOOK if booked == 'refunded' and not more else 'PAID_AND_OPEN_AGAIN' if booked == 'refunded' else 'PAID_AND_SHOWN_OPEN'], [] if more else [r.LOOK]), (booked, more))
        # whether money can still come is the state of the payment, whatever the page says (item 25)
        for state in ('processing', 'requires_action', 'requires_capture', 'requires_confirmation', 'something_new'):
            self.assertEqual([held(charge=None, intent=state, page=p) for p in ('complete', 'expired', 'open')], [['PAID_PAGE_UNKNOWN']] * 3, state)
            self.assertEqual(held(charge=None, intent=state, known=True), [])  # Finance knows the page, and judges it itself
        for state in ('canceled', 'requires_payment_method'):
            self.assertEqual([held(charge=None, intent=state, page=p) for p in ('complete', 'expired', 'open')], [[], [], ['OPEN_PAGE_UNKNOWN']], state)
        self.assertEqual([held(charge=None, page=p) for p in ('complete', 'expired')], [['PAID_PAGE_UNKNOWN'], []])  # done, and it names no payment
        # all of it is back with him, by a refund, by a dispute that we have lost, or by both (item 26)
        self.assertEqual([held(dispute=state) for state in ('needs_response', 'under_review', 'won', 'lost')], [['PAID_PAGE_UNKNOWN']] * 3 + [[]])
        self.assertEqual(held(back=150000, refund='pending'), ['PAID_PAGE_UNKNOWN'])  # not back yet
        self.assertEqual([held(back=n, dispute='lost') for n in (0, 50000)], [[], [r.LOOK]])
        # a page that was made while the log was read is no news; one that is named already is
        name = {'invoice': one, 'client': 'acme', 'lost': False, 'settled': None, 'cents': 150000, 'page': 'cs_1', 'payment': 'pi_p', 'why': 'PAID_PAGE_UNKNOWN', 'do': 'nobody is asked for this money again'}
        self.assertEqual([held(works=w, age=a, named=n) for w, a, n in ((True, 5, ()), (False, 5, ()), (True, 5, [name]), (True, r.READING, ()))], [[], ['PAID_PAGE_UNKNOWN'], ['PAID_PAGE_UNKNOWN'], ['PAID_PAGE_UNKNOWN']])
        # Stripe does not list it any more: that ends nothing. Only a fact does
        self.assertEqual(held(listed=False), [])
        self.assertEqual(held(listed=False, named=[name]), ['PAID_PAGE_UNKNOWN'])
        self.assertEqual([held(listed=False, named=[name], **more) for more in ({'invoice': 'paid'}, {'back': 150000})], [[], []])
        self.x.sessions['cs_1'] = {'id': 'cs_1', 'client_reference_id': 'something of another business', 'status': 'open', 'created': 1}
        self.assertEqual(self.x.report()['pages'], [])
        self.x.sessions['cs_1']['status'] = 'a new one'
        self.refuses('names a state', self.x.report)

    def test_made_since_the_loss(self):
        """Item 106. By the place in Finance's log, whatever the clocks say; or, after another loss, by the time, with ten minutes to the safe side."""
        self.assertEqual([r.since(line, 0, 10, 10 ** 9) for line in (9, 10, 11)], [False, False, True])
        self.assertEqual([r.since(5, born, lines, 5000) for lines in (10, None) for born in (4399, 4400, 4401, 9000)], [False, False, True, True] * 2)
        x = Company(1)
        first = x.report()
        self.assertEqual(first['backup_lines'], len(x.lines))
        x.write('later', [])
        self.assertEqual([r.compare(x.books(), x.stripe(), 'acct_x', False, x.at, r.SHOW, before=b, works=True)['backup_lines'] for b in (first, {}, None)], [first['backup_lines'], None, None])

    def test_the_number_of_a_lost_invoice_is_gone_for_good(self):
        """Item 106. Stripe names it and the books do not have it: that is all. Paid, given back, never paid, settled, not listed any more: it stays. One that Finance knows is none, void or not; nor is one of a page that was made while the log was read."""
        one, two, known = ('fin-inv-' + x * 26 for x in 'ABK')
        x = Company(1)
        x.pay('p', book=False)
        x.put('invoices', known, status='void', client_id='acme')
        for n, (name, state) in enumerate(((one, 'complete'), (two, 'expired'), (known, 'expired'), ('something of another business', 'open'))):
            x.sessions['cs_%d' % n] = {'id': 'cs_%d' % n, 'client_reference_id': name, 'status': state, 'payment_intent': 'pi_p' if name == one else None, 'amount_total': 150000, 'created': x.at - 10, 'expires_at': START}

        def look(before=None, works=False):
            return r.compare(x.books(), x.stripe(), 'acct_x', False, x.at, r.SHOW, (before or {}).get('pages', ()), works=works, before=before)
        got = look()
        self.assertEqual((got['numbers'], r.door(got)['numbers']), ([one, two], [one, two]))
        x.refund('p', 150000, book=False)
        got = look(got, works=True)
        self.assertEqual((got['pages'], got['numbers']), ([], [one, two]))
        x.sessions.clear()
        self.assertEqual((look(got, works=True)['numbers'], look()['numbers']), ([one, two], []))
        x.sessions['cs_9'] = {'id': 'cs_9', 'client_reference_id': one, 'status': 'open', 'payment_intent': None, 'amount_total': 150000, 'created': x.at - 10, 'expires_at': START}
        self.assertEqual([look(b, works=True)['numbers'] for b in ({}, {'anew': True})], [[], [one]])
        x.at += r.READING
        self.assertEqual(look({}, works=True)['numbers'], [one])

    def test_what_may_be_the_same_work_stands_by_itself(self):
        """Items 66, 74 and 92. An entry that a person's `settled` has made hangs on no payment. It leaves by a release that was given after it, a void, or when it is paid; it rests only while all is back with the client and no lost payment stands."""
        name = {x: 'fin-inv-' + x * 26 for x in 'ABN'}
        x = Company(1)
        for n, inv in (('1', 'A'), ('2', 'B')):
            x.pay(n, book=False)
            x.sessions['cs_' + n] = {'id': 'cs_' + n, 'client_reference_id': name[inv], 'status': 'complete', 'payment_intent': 'pi_' + n, 'amount_total': 150000, 'created': START, 'expires_at': START}
        x.put('invoices', name['N'], status='issued', client_id='acme', total='1500.00')

        def look(before):
            got = r.compare(x.books(), x.stripe(), 'acct_x', False, x.at, r.SHOW, before.get('pages', ()), before=before)
            return got, name['N'] in r.held_by_name(got)

        def fails(refund):
            x.refunds[refund]['status'] = 'failed'
            x.refunds[refund]['failure_balance_transaction'] = x.txn(150000, 0, refund, 'refund_failure')
        entry = {'for': ['cs_1'], 'client': 'acme', 'cents': 150000, 'rests': False}
        got, held = look({'stay_held': {name['N']: entry}})
        self.assertEqual((held, got['stay_held']), (True, {name['N']: entry}))
        x.refund('1', 150000, book=False)  # all of the first is back, but the second is lost: nothing changes. Then that one is back too, and nothing is held. One refund fails: held again
        got, held = look(got)
        self.assertTrue(held)
        x.refund('2', 150000, book=False)
        got, held = look(got)
        self.assertEqual((held, got['pages'], got['stay_held'][name['N']]['rests']), (False, [], True))
        first, second = x.refunds
        fails(first)
        got, held = look(got)
        self.assertTrue(held)
        # a person lets it go, for this payment. It goes back, and comes once more: his word is spent
        got['let_go'][name['N']] = got['stay_held'].pop(name['N'])['for']
        got, held = look(got)
        self.assertEqual((held, got['let_go']), (False, {name['N']: ['cs_1']}))
        x.refund('1', 150000, book=False)
        self.assertEqual(look(got)[0]['let_go'], {})
        for status in ('void', 'paid'):
            x.put('invoices', name['N'], status=status, client_id='acme', total='1500.00')
            self.assertEqual([look({k: {name['N']: v}})[0][k] for k, v in (('stay_held', entry), ('let_go', ['cs_2']))], [{}, {}])

    def test_what_the_door_is_told(self):
        """Item 38: as long as money stands at Stripe for an invoice that Finance does not know, no page is made for any invoice. That its name is back ends nothing."""
        one, other = 'fin-inv-' + 'A' * 26, 'fin-inv-' + 'B' * 26

        def begin(**more):
            x = Company(1)
            x.pay('p', book=False, **more)
            x.sessions['cs_1'] = {'id': 'cs_1', 'client_reference_id': one, 'status': 'complete', 'payment_intent': 'pi_p', 'amount_total': 150000, 'created': START, 'expires_at': START}
            return x

        def again(x, before):
            return r.compare(x.books(), x.stripe(), 'acct_x', False, x.at, r.SHOW, before['pages'])
        x = begin()
        got = x.report()
        row = got['pages'][0]
        self.assertEqual((row['why'], row['lost'], row['client'], row['cents'], row['made'], row['payment'], row['page'], row['settled']), ('PAID_INVOICE_UNKNOWN', True, None, 150000, r.time.strftime('%Y-%m-%d %H:%M UTC', r.time.gmtime(START)), 'pi_p', 'cs_1', None))
        for text in ('no payment page is made for any invoice', 'recovery settled pi_p', 'the number of this invoice is never used again'):
            self.assertIn(text, row['do'])
        shut = {'no_void': [one], 'buys': [], 'names': [one], 'all': True, 'free': [], 'numbers': [one], 'turn': 0}
        self.assertEqual(r.door(got), shut)
        self.assertEqual(r.door({**got, 'released': [other]}), {**shut, 'free': [other]})
        self.assertEqual(r.door({**got, 'released': [other, one]}), {**shut, 'free': [other]})
        self.assertNotEqual(r.yes_to({**got, 'released': [other]}), r.yes_to(got))
        # a person has said that it is settled: its own name stays, and that is in the yes; undone, it stands again
        for settled, everything in (({'at': 1}, False), (None, True)):
            row['settled'] = settled
            later = again(x, got)
            self.assertEqual((later['pages'][0]['settled'], r.door({**later, 'released': [other]})), (settled, {**shut, 'no_void': [one] if everything else [], 'all': everything, 'free': [other] if everything else []}))
            self.assertEqual(r.yes_to(later) == r.yes_to(x.report()), everything)
        # the invoice is void: nothing can be booked to it either
        x.put('invoices', one, status='void', client_id='acme')
        later = again(x, got)
        self.assertEqual(([(p['why'], p['lost'], p['client']) for p in later['pages']], r.door(later)['all'], later['numbers']), ([('PAID_PAGE_UNKNOWN', True, 'acme')], True, []))
        x.put('receipts', 'rct_p', status='unapplied', invoice_id=None, stripe={'payment_intent': 'pi_p'})
        self.assertEqual([(p['why'], p['lost']) for p in again(x, got)['pages']], [('PAID_AND_UNAPPLIED', True)])
        # an invoice that was there before its page is not lost: it is in doubt, and held by its name
        x = Company(1)
        x.put('invoices', one, status='issued', client_id='acme')
        x.at += 1
        x.pay('p', book=False)
        x.sessions['cs_1'] = {'id': 'cs_1', 'client_reference_id': one, 'status': 'complete', 'payment_intent': 'pi_p', 'amount_total': 150000, 'created': x.at, 'expires_at': x.at}
        self.assertEqual([(p['why'], p['lost']) for p in x.report()['pages']], [('PAID_PAGE_UNKNOWN', False)])
        # a void invoice takes no payment, whenever it was made: another one may stand in its place. The money booked to that one has a home, but not as long as the first can be asked for too
        for booked, invoice, status, wants in ((None, None, 'void', [('PAID_PAGE_UNKNOWN', True)]), ('unapplied', None, 'void', [('PAID_AND_UNAPPLIED', True)]), ('matched', other, 'void', []),
                                               ('matched', other, None, []), ('unapplied', other, None, [('PAID_INVOICE_UNKNOWN', True)]), ('matched', 'fin-inv-' + 'C' * 26, None, [('PAID_INVOICE_UNKNOWN', True)])):
            x = begin()
            x.at += 1000
            x.put('invoices', other, status='paid', client_id='acme')
            if status:
                x.put('invoices', one, status=status, client_id='acme')
            if booked:
                x.put('receipts', 'rct_p', status=booked, invoice_id=invoice, stripe={'payment_intent': 'pi_p'})
            for listed in (True, False):
                got = x.report(r.SHOW) if listed else again(x, got)
                self.assertEqual([(p['why'], p['lost']) for p in got['pages']], wants, (booked, invoice, status, listed))
                x.sessions.pop('cs_1', None)
        # it was held, then it is booked to this invoice, and Stripe does not list the page any more
        x = begin()
        got = x.report()
        x.put('receipts', 'rct_p', status='matched', invoice_id=one, stripe={'payment_intent': 'pi_p'})
        del x.sessions['cs_1']
        x.put('invoices', one, status='issued', client_id='acme')
        self.assertEqual(again(x, got)['pages'], [])
        # the invoice is paid by bank: it is held no more, but this money stays named until it is back with him and Finance's break is closed. A break that was closed while the money is here ends nothing: the sum does
        for ends in (None, 'resolved', 'explained', 'given back', 'half', 'applied', 'under way', 'opened again'):  # opened again: Finance's own payment, given back, and the refund has failed (round 16, item 14)
            x = begin()
            x.sessions['cs_1']['created'] = x.at + 10
            x.put('invoices', one, status='paid', client_id='acme')
            x.put('receipts', 'rct_b', status='matched', invoice_id=one)
            if ends == 'under way':
                x.intents['pi_p'] = 'processing'
            else:
                x.book('F13u|pi_p', 150000)
                x.book('F13f|pi_p', -500, '5020')
                x.put('receipts', 'rct_p', status={'applied': 'matched', 'opened again': 'refunded'}.get(ends, 'unapplied'), invoice_id={'applied': other, 'opened again': one}.get(ends), stripe={'payment_intent': 'pi_p'})
                x.put('breaks', 'brk_1', leg='unapplied_cash', status=ends if ends in ('resolved', 'explained') else 'open', receipt_id='rct_p')
            if ends in ('given back', 'half'):
                x.refund('p', 150000 if ends == 'given back' else 50000, book=False)
            got, wants = x.report(r.SHOW), {'resolved': None, 'applied': None, 'given back': None, 'half': 100000, 'opened again': None}.get(ends, 150000)
            self.assertEqual(([p['why'] for p in got['pages']], [(m['invoice'], m['client'], m['left'], m['payment'], m['break']) for m in got['surplus']]), ([r.LOOK] if ends in ('resolved', 'opened again') else [], [] if wants is None else [(one, 'acme', wants, 'pi_p', None if ends == 'under way' else 'brk_1')]), ends)
            if wants:
                self.assertIn({'under way': 'still under way', 'half': 'not in the books yet'}.get(ends, 'give him back 1500.00 usd of pi_p'), got['surplus'][0]['do'].lower())
        # money that Finance has booked to another invoice holds nothing here (item 18); money of a bank line pays this one, whatever Finance shows (item 16); the bank decides before anybody gives back (item 17)
        for receipt, bank, dispute, wants in ((other, None, None, None), (one, None, None, 'once more in the Stripe Dashboard'), (one, None, 'needs_response', 'The bank decides'), (one, 'matched', 'lost', 'first do what its line under missing says'), (one, 'returned', 'lost', None)):
            x = begin()
            x.put('invoices', one, status='issued', client_id='acme')
            x.put('invoices', other, status='issued', client_id='acme')
            x.put('receipts', 'rct_p', status='refunded', invoice_id=receipt, stripe={'payment_intent': 'pi_p'})
            if bank:
                x.put('receipts', 'rct_b', status=bank, invoice_id=one)
            if dispute:
                x.dispute('p', 150000, status=dispute, book=False)
            got = x.report(r.SHOW)
            self.assertEqual(len(got['pages']), 1 if wants else 0, (receipt, bank, dispute))
            for p in got['pages']:
                self.assertIn(wants, p['do'])
                self.assertEqual((r.door(got)['names'], r.door(got)['all'], 'held' in r.is_open(got)), ([one], False, p['why'] != 'PAID_AND_SHOWN_OPEN' or p['state'] != 'shown'))
        # Andre has closed the break of a second payment, and its refund has failed, after that or before: the money is here either way, and that is what is said (round 17, item 9)
        for closed in (-50, 50):
            x = begin()
            x.put('invoices', one, status='paid', client_id='acme')
            x.put('receipts', 'rct_p', status='unapplied', invoice_id=None, stripe={'payment_intent': 'pi_p'})
            f = x.refunds[x.refund('p', 150000)]
            t = x.txns[x.txn(150000, 0, f['id'], 'refund_failure')]
            f.update(status='failed', failure_balance_transaction=t['id'])
            x.book('F7r|' + t['id'], 150000)
            x.put('breaks', 'brk_1', leg='unapplied_cash', status='resolved', receipt_id='rct_p', resolution={'at': r.datetime.fromtimestamp(t['created'] + closed).astimezone().isoformat()})
            x.put('receipts', 'rct_b', status='matched', invoice_id=one)
            x.book('F13u|pi_p', 150000)
            x.book('F13f|pi_p', -500, '5020')
            got = x.report(r.SHOW)
            self.assertEqual((got['surplus'], [(p['why'], p['facts']['stripe'], p['facts']['bank']) for p in got['pages']]), ([], [(r.LOOK, 150000, 150000)]), closed)
        # a report of which only one copy was read holds everything, also if no lost payment stands in it: it may be from before that was known (item 19)
        self.assertEqual([r.door({'pages': [], **more})['all'] for more in ({}, {'one_copy': True})], [False, True])
        # who has paid twice is held by his name before anybody gives back; and each of these is open work (items 22, 19)
        for more, names, wants in (({'surplus': [{'invoice': one}]}, [one], {'twice': 1}), ({'stay_held': {other: {'rests': False}}}, [other], {'same_work': 1}), ({'stay_held': {other: {'rests': True}}}, [], {})):
            self.assertEqual((r.door({'pages': [], **more})['names'], r.is_open({'pages': [], **more})), (names, wants))
        # a payment that has succeeded, and Stripe lists no charge of it: it may be with us; and what is held for two pages rests only when the money of both is back (item 19)
        self.assertEqual(r.with_us(r.OfPayments(NS(payment_intents={'pi_p': {'status': 'succeeded'}}, charges={}, refunds={}, disputes={}), 0), 'pi_p'), 'pending')
        pages = NS(sessions={'cs_1': {'status': 'expired'}, 'cs_2': {'status': 'open'}}, payment_intents={}, charges={}, refunds={}, disputes={})
        books = NS(kept={'invoices': {other: {'status': 'issued', 'client_id': 'acme', 'total': '1.00'}}})
        self.assertEqual([r.stay_held(books, pages, [], {'stay_held': {other: {'for': which, 'rests': False}}})['stay_held'][other]['rests'] for which in (['cs_1'], ['cs_1', 'cs_2'])], [True, False])
        # of two that Finance has booked to one invoice nobody knows which is the one too many: the numbers are said
        for rows, wants in ((('rct_p', 'rct_b'), [r.LOOK]), (('rct_b', 'rct_p'), [r.LOOK]), (('rct_p',), [])):
            x = begin()
            x.put('invoices', one, status='paid', client_id='acme')
            for name in rows:
                x.put('receipts', name, status='matched', invoice_id=one, **({'stripe': {'payment_intent': 'pi_p'}} if name == 'rct_p' else {}))
            x.book('F13|pi_p', 150000)
            x.book('F13f|pi_p', -500, '5020')
            self.assertEqual([p['why'] for p in x.report(r.SHOW)['pages']], wants, rows)
        # Finance's own payment of a void invoice, whose refund has failed: it holds nothing, and it belongs to the client; a refund that stands is named no more (round 16, items 12 and 14)
        for given_back in (False, True):
            x = begin()
            x.put('invoices', one, status='void', client_id='acme')
            x.put('receipts', 'rct_p', status='refunded', invoice_id=one, stripe={'payment_intent': 'pi_p'})
            if given_back:
                x.refund('p', 150000, book=False)
            got = x.report(r.SHOW)
            self.assertEqual((got['pages'], r.door(got)['all'], [(m['left'], 'belongs to the client' in m['do']) for m in got['surplus']]), ([], False, [] if given_back else [(150000, True)]))
            if not given_back:  # and as long as it is not decided nothing is given back
                x.dispute('p', 150000, book=False)
                self.assertEqual([m['do'] for m in x.report(r.SHOW)['surplus']], [r.THE_BANK_DECIDES])
        # the money is back
        x = begin()
        got = x.report()
        x.put('invoices', one, status='issued', client_id='acme')
        x.refund('p', 150000, book=False)
        self.assertEqual(again(x, got)['pages'], [])
        # not listed any more, and known again
        x = begin()
        got = x.report()
        x.put('invoices', one, status='paid', client_id='acme')
        del x.sessions['cs_1']
        self.assertEqual([p['invoice'] for p in again(x, got)['pages']], [one])

    def test_pages_from_before_that_can_still_be_paid(self):
        """Item 38, answer C: Finance knew them at the backup, and they are open at Stripe. They are named as long as a lost payment stands, and refuse nothing."""
        one, known = 'fin-inv-' + 'A' * 26, 'fin-inv-' + 'K' * 26
        x = Company(1)
        x.put('invoices', known, status='issued', client_id='acme')
        x.put('stripe_sessions', 'cs_k', invoice_id=known, status='open')
        x.sessions['cs_k'] = {'id': 'cs_k', 'client_reference_id': known, 'status': 'open', 'payment_intent': None, 'amount_total': 99700, 'created': START, 'expires_at': START + 86400}
        self.assertEqual(x.report()['open_pages'], [])  # nothing is lost
        x.sessions['cs_1'] = {**x.sessions['cs_k'], 'id': 'cs_1', 'client_reference_id': one}
        got = x.report()
        self.assertEqual(([(p['why'], p['lost']) for p in got['pages']], [(p['invoice'], p['client'], p['cents'], p['page'], p['ends']) for p in got['open_pages']]), ([('OPEN_PAGE_UNKNOWN', True)], [(known, 'acme', 99700, 'cs_k', START + 86400)]))
        x.sessions['cs_k']['created'] = x.at + 10 ** 6  # made after the backup: a released one
        self.assertEqual(x.report()['open_pages'], [])

    def test_the_yes_names_the_held_invoices(self):
        x = Company(1)
        got = x.report()
        page = {'invoice': 'i', 'why': 'PAID_AND_UNAPPLIED', 'page': 'cs'}
        self.assertEqual(len({r.yes_to(got), r.yes_to({**got, 'pages': [page]}), r.yes_to({**got, 'pages': [{**page, 'why': 'PAID_BY_HAND'}]})}), 3)
        self.assertEqual(r.yes_to({**got, 'pages': [page]}), r.yes_to({**got, 'pages': [{**page, 'page': 'other'}]}))
        lost = {**page, 'lost': True}  # a person's word is in it: settled, and released
        self.assertEqual(len({r.yes_to({**got, 'pages': [lost]}), r.yes_to({**got, 'pages': [{**lost, 'settled': {'at': 1}}]}), r.yes_to({**got, 'pages': [lost], 'released': ['j']})}), 3)
        self.assertIn('went out by bank or rail', got['not_known_here'])

    def test_what_a_missing_line_says(self):
        x = Company(1)
        x.pay('a', 1000, 0, book=False)
        x.refund('c0', 100)
        x.refunds['re_1']['failure_balance_transaction'] = x.txn(100, 0, 're_1', 'refund_failure')
        x.refund('a', 50, book=False)
        x.dispute('c0', 100, book=False)
        x.payout(10, book=False)
        x.payouts['po_1']['arrival_date'] = None
        got = x.report()['missing']
        self.assertEqual([(m['cents'], m['payment'], m['do'].split(' again')[0].removeprefix('have Stripe send ')) for m in got], [
            (1000, 'pi_a', 'payment_intent.succeeded of pi_a'), (100, 'pi_c0', 'refund.failed of pi_c0'), (-50, 'pi_a', 'charge.refunded of pi_a'), (-100, 'pi_c0', 'the newest charge.dispute event of du_c0'),
            (-1500, 'pi_c0', 'the newest charge.dispute event of du_c0'), (-10, None, 'payout.paid of po_1')])

    def test_the_older_lines_can_be_a_debt(self):
        x = Company()
        x.at -= 400 * DAY
        x.txn(-1234, 0, None, 'other')
        x.at = START
        x.pay('new')
        self.assertIn('a correction, credit 1060 12.34', x.report()['missing'][0]['do'])

    def test_money_of_another_line_is_no_money_of_this_one(self):
        x = Company(1)
        tid = x.txn(-500, 0, None, 'stripe_fee')
        x.book('F7|' + tid, -700, '1300')
        x.book('F7|txn_none', -9, '1300')
        self.assertEqual([(d['whose'], d['why'], d['booked_cents']) for d in self.refuses('disagree', x.report).report['disagree']], [('txn_2', 'OTHER_SUM', -700), ('txn_none', 'NOT_AT_STRIPE', -9)])

    def test_the_mode(self):
        for live, says in ((False, 'TEST'), (True, 'LIVE')):
            x = Company()
            x.write('lease', [])
            real = x.answer
            x.answer = lambda path, q, live=live, real=real: {**real(path, q), 'livemode': live} if path == '/v1/balance' else real(path, q)
            self.assertEqual(r.compare(x.books(), x.stripe(live=live), 'acct_x', live, x.at)['mode'], says)

    def test_a_failed_payment_with_a_refund(self):
        x = Company(1)
        x.pay('a', 1000, 0, book=False)
        x.refund('a', 100, book=False)
        x.charges['ch_a'].update(status='failed', failure_balance_transaction=x.txn(-1000, 0, 'ch_a', 'payment_failure_refund'))
        got = x.report()
        self.assertEqual(([m['cents'] for m in got['missing']], len(got['came_and_went'])), ([-100], 2))

    def test_other_events_and_keys(self):
        x = Company(1)
        x.events.append({'event_id': 'legal-1', 'department': 'legal', 'event_type': 'journal_entry_posted', 'subject_id': 'x', 'payload_sha256': '0'})
        x.book('F13', 10)
        self.assertEqual([d['what'] for d in self.refuses('disagree', x.report).report['disagree']], ['by hand'])
        x.events.append({'department': 'legal'})
        self.refuses('without a name', x.books)


class TheWholeDifference(Any):
    def test_by_chance(self):
        """Any mixture of hand entries, reversals whole and partial, reversals of reversals, equal sums, and everything that Stripe does: the report explains the whole difference, and when it says that nothing
        is missing, on its way or in disagreement, the balances are equal."""
        sound = refused = 0
        for seed in range(3000):
            chance = random.Random(seed)
            x, entries = Company(1), []
            for n in range(chance.randrange(1, 9)):
                x.at += chance.choice((0, 60, 3600, 40 * DAY))
                what, cents, book = chance.randrange(8), chance.choice((1000, 1000, 2000, 3000)), chance.random() < .5
                if what == 0:
                    x.payout(cents, book=book, status=chance.choice(('paid', 'in_transit', 'pending')), name=f'po_{n}')
                elif what == 1:
                    x.payout(cents, book=book, status=chance.choice(('failed', 'canceled')), name=f'po_{n}')
                    if chance.random() < .7:
                        x.txn(cents, 0, f'po_{n}', 'payout_failure')
                elif what == 2:
                    x.txn(-cents, 0, None, 'stripe_fee')
                elif what == 3:
                    x.pay(f'n{n}', cents, 100, book=book)
                elif what == 4:
                    x.refunds[f're_w{n}'] = {'id': f're_w{n}', 'payment_intent': 'pi_c0', 'balance_transaction': None, 'failure_balance_transaction': None, 'amount': cents, 'created': x.at, 'status': chance.choice(('pending', 'failed', 'canceled'))}
                    if book:
                        x.book(f'F7r|pi_c0|{n}.00', -cents)
                elif what == 5 and entries:
                    e, was = chance.choice(entries)
                    back = -was if chance.random() < .7 else -was // 2
                    entries.append((x.book(f'corr|{n}', back, '5020', memo='correction', reverses=e), back))
                else:
                    c = chance.choice((cents, -cents))
                    entries.append((x.book(f'corr|{n}', c, '5020', memo='correction'), c))
            with self.subTest(seed):
                try:
                    got = x.report()
                except r.Refused as exc:
                    self.assertEqual(str(exc), 'books and Stripe disagree')
                    self.assertEqual(x.report(exc.accept)['disagree'], exc.report['disagree'])
                    got, refused = exc.report, refused + 1
                gap = sum(t['net'] for t in x.txns.values()) - r.booked(x.books())
                part = got['explained']
                self.assertEqual((gap, gap), (part['difference_cents'], part['missing_cents'] + part['on_its_way_cents'] + part['disagree_cents']))
                self.assertEqual(part['missing_cents'], sum(m['cents'] for m in got['missing']))
                if not got['missing'] and not got['disagree'] and not any(w['differs'] for w in got['on_its_way']):
                    self.assertEqual(gap, 0)
                    sound += 1
        self.assertGreater(min(sound, refused), 100)

    def test_a_gap_that_nobody_explains(self):
        x = Company(1)
        real = r.lacks
        try:
            r.lacks = lambda rows, total: []
            x.pay('late', book=False)
            exc = self.refuses('does not explain the whole difference', lambda: x.report(r.SHOW))
        finally:
            r.lacks = real
        self.assertFalse(hasattr(exc, 'accept'))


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
