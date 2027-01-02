"""Round 18. One rule: a name leaves the door only by facts that are whole and of that moment; and what shuts is taken at once, always.

Whole: whatever row one of Stripe's lists lacks, the comparison is refused, or it says exactly what it would have said. Of that moment: a coordinator, a person and the door of Finance live through random histories together: money
comes, hours pass, somebody compares, somebody gives a word; and a page goes out only if, at the moment when the door opened, nothing of the money was here or under way, or a person had been shown exactly what was here.

Real: recovery_books, release, after_recovery, keep_report, the owner's side of the list (recovery_owner) and the door (money_hold). Stand-in: the books and the account of test_one_invoice_one_sum.Life, and the wire."""
import copy
import http.client
import pathlib
import random
import re
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import after_recovery
import cold_front
import recovery_books as r
import recovery_controller
import release
from test_one_invoice_one_sum import advice as advice_of
from test_the_word import Shop
from test_one_invoice_one_sum import D0, DUE, ONE, Life, history, live, look

OTHER, LOST = 'fin-inv-' + 'B' * 26, 'fin-inv-' + 'L' * 26
LISTS = ('balance_transactions', 'charges', 'refunds', 'disputes', 'payouts', 'sessions', 'payment_intents')
OBSERVATION, AGAIN = recovery_controller.observation, after_recovery.again
GONE = 'short; ask again|do not add up'


def rows_of(x):
    """{list: names}."""
    return {**{'sessions': set(x.sessions), 'charges': set(x.charges), 'refunds': set(x.refunds), 'disputes': set(x.disputes), 'balance_transactions': set(x.txns), 'payouts': set(x.payouts)}, 'payment_intents': set(x.payment_intents())}


def says(got):
    """What a comparison does to the door, and what a person reads."""
    return r.found(got), {n: release.no_page(f) for n, f in got['invoices'].items()}, [(p['why'], p['invoice'], p['do'], p.get('facts')) for p in got['pages']], [(p['payment'], p['do']) for p in got['surplus']], [m['id'] for m in got['missing']], r.is_open(got)


class Whole(unittest.TestCase):
    def lacks(self, x, names):
        """-> what is wrong if the lists do not show these names, or None."""
        before = copy.deepcopy(x.before)
        want = says(look(x))
        x.hidden, x.before = set(names), before
        try:
            got = says(look(x))
        except r.Refused as exc:
            return None if any(w in str(exc) for w in GONE.split('|')) else 'refused otherwise: ' + str(exc)
        finally:
            x.hidden, x.before = set(), before
        return None if got == want else 'accepted, and it says something else: %s' % [(a, b) for a, b in zip(got, want) if a != b][:1]

    def test_a_list_that_lacks_a_row(self):
        found, count = {}, {}
        for seed in range(150):
            steps, media, loss, _ = history(seed)
            x = live(steps, media, loss)
            if seed % 2:
                x.before = look(x)
            for name, rows in rows_of(x).items():
                first = {n for n in rows if n.startswith('cs_u') and not x.before and x.sessions[n]['status'] == 'open'} if name == 'sessions' else set()  # an open page that nobody has ever seen, and Finance does not know: nothing at all says that it is there (INTERFACE 4j)
                rows = rows - first
                for hidden in [*({row} for row in rows), *([rows] if len(rows) > 1 else [])]:
                    count[name] = count.get(name, 0) + 1
                    bad = self.lacks(x, hidden)
                    if bad:
                        found.setdefault((name, bad[:60]), (seed, steps, sorted(hidden), bad))
        self.assertFalse(found, '\n'.join(map(str, found.values())))
        self.assertGreater(min(count[n] for n in LISTS if n != 'payouts'), 20)

    def lost(self, *steps):
        """Everything after the backup, for an invoice that the books do not have."""
        x = Life()
        x.heard, x.known = False, 'issued'
        for step in steps:
            x.does(step)
        x.lines = [line for line in x.lines if ONE.encode() not in line]
        return x

    def books(self, x):
        books = x.books()
        books.kept['invoices'].pop(ONE, None)
        return books

    def compares(self, x, books, before=None):
        return r.compare(books, x.stripe(), 'acct_x', False, x.at + 60, r.SHOW, (before or {}).get('pages', ()), False, before)

    def test_a_paid_page_of_a_lost_invoice_that_no_list_shows(self):
        """B3. Nobody has ever seen the page; its payment carries the invoice. If Stripe has no page either, the payment stands for it: all are held, and the number is never used again."""
        x = Life()
        x.heard, x.known = False, 'issued'
        x.does('page')
        books = self.books(x)
        x.hidden = {'cs_p0'}
        with self.assertRaisesRegex(r.Refused, GONE):
            self.compares(x, books)
        page = x.sessions.pop('cs_p0')
        got = self.compares(x, books)
        self.assertEqual((r.found(got), [(p['why'], p['lost'], p['payment']) for p in got['pages']]), ({'shut': ['pi_p0'], 'numbers': [ONE]}, [('PAID_INVOICE_UNKNOWN', True, 'pi_p0')]))
        # N5: if Stripe lists the real page after all it is the same name, so a word about it stands
        x.sessions['cs_p0'], x.hidden = page, set()
        self.assertEqual(r.found(self.compares(x, books, got))['shut'], ['pi_p0'])

    def test_an_open_page_that_was_seen_once(self):
        """Finance does not know it, and nobody has paid: only the last look knows of it. Not listed: short. Stripe says that it does not exist: nobody can pay by it."""
        x = Life()
        x.heard, x.known = False, 'issued'
        x.does('an unknown page')
        got = look(x)
        self.assertTrue(release.no_page(got['invoices'][ONE]))
        x.before, page = got, next(iter(x.sessions))
        x.hidden = {page}
        with self.assertRaisesRegex(r.Refused, GONE):
            look(x)
        del x.sessions[page]
        self.assertEqual(release.no_page(look(x)['invoices'][ONE]), [])

    def test_an_answer_that_says_nothing(self):
        """R46-BLA-1. A 200 without the thing that was asked for is no answer: it never means that the thing does not exist, and no list that is not whole means that nothing belongs to a payment."""
        x = Life()
        x.heard, x.known = False, 'issued'
        x.does('an unknown page')
        x.before, page = look(x), next(iter(x.sessions))
        x.hidden, real = {page}, x.call
        for said in (None, {}, [], 'x', {'id': 'cs_other', 'status': 'expired'}, {'object': 'list', 'data': []}):
            x.call = lambda method, path, query=None: ('ok', 200, said) if path.endswith(page) else real(method, path, query)
            with self.assertRaisesRegex(r.Refused, 'Stripe was not read', msg=str(said)):
                look(x)
        x = Life()
        x.does('page')
        x.charges['ch_p0'].update(amount_refunded=DUE)
        real = x.call
        look(x)  # asked, and Stripe says whole that there is none
        for said in ({}, {'object': 'list', 'data': None, 'has_more': False}, {'object': 'list', 'data': []}, {'object': 'list', 'data': [], 'has_more': True}, {'object': 'list', 'data': {}, 'has_more': False}):
            x.call = lambda method, path, query=None: ('ok', 200, said) if 'charge' in dict(query) else real(method, path, query)
            with self.assertRaisesRegex(r.Refused, 'is not whole', msg=str(said)):
                look(x)

    def test_a_list_that_lags_behind_the_lines(self):
        """R46-BLA-2. The list still shows the thing of a moment ago, at every reading, and a line of money says more. Asked for by its name the thing says so too: nothing is judged by that reading."""
        for path, steps in (('/v1/refunds', ['page', ('refund', 'p0'), ('refund fails', 'p0')]), ('/v1/disputes', ['page', ('dispute', 'p0'), ('lost', 'p0'), ('won', 'p0')])):
            for heard in (True, False):
                x = Life()
                for step in steps[:-1]:
                    x.does(step)
                was = copy.deepcopy(x)
                x.heard, x.known = heard, x.inv['status']
                x.does(steps[-1])
                real = x.answer
                look(x)
                x.answer = lambda p, q: was.answer(p, q) if p == path and not set(q) & {'payment_intent', 'charge'} else real(p, q)
                with self.assertRaisesRegex(r.Short, 'is short', msg=path):
                    look(x)

    def test_a_line_that_its_own_thing_never_names(self):
        """An extra fee on a dispute: list and thing say the same, and will say it for ever. That stops nobody; and if the thing cannot be asked for, the reading is none."""
        x = Life()
        for step in ('page', ('dispute', 'p0')):
            x.does(step)
        x.txn(-700, 0, 'du_p0', 'adjustment')
        got = look(x)
        self.assertEqual([m['cents'] for m in got['missing']], [-700])
        real = x.call
        x.call = lambda method, path, query=None: ('http', 500, None) if path == '/v1/disputes/du_p0' else real(method, path, query)
        with self.assertRaisesRegex(r.Refused, 'Stripe was not read'):
            look(x)

    def under_way(self, kind):
        """Paid, and a refund or a dispute is there that no line of money names yet. Only its charge says that there is one. -> (life, its name)"""
        x = Life()
        x.does('page')
        x.heard, x.known = False, 'paid'
        if kind == 'refunds':
            x.does(('refund under way', 'p0'))
            name = x.paid['p0']['re'][0]
            x.txns.pop(x.refunds[name]['balance_transaction'])
            x.refunds[name]['balance_transaction'] = None
        else:
            name = 'du_p0'
            x.disputes[name] = {'id': name, 'payment_intent': 'pi_p0', 'charge': 'ch_p0', 'status': 'warning_needs_response', 'balance_transactions': [], 'created': x.at}
            x.charges['ch_p0']['disputed'] = True
        return x, name

    def test_a_refund_or_a_dispute_whose_charge_is_not_named(self):
        """R46-CF-2. Stripe may leave the charge out of a refund or a dispute. It was asked for what belongs to this charge, so what it answers does; and an answer about another charge is none."""
        for kind in ('refunds', 'disputes'):
            x, name = self.under_way(kind)
            getattr(x, kind)[name]['charge'] = None
            x.hidden, real = {name}, x.answer
            x.answer = lambda path, q: {'object': 'list', 'data': [getattr(x, kind)[name]], 'has_more': False} if path == '/v1/' + kind and 'charge' in q else real(path, q)
            with self.assertRaisesRegex(r.Refused, 'is short', msg=kind):
                look(x)
            getattr(x, kind)[name]['charge'] = 'ch_other'
            with self.assertRaisesRegex(r.Refused, 'is not whole', msg=kind):
                look(x)

    def test_each_witness_by_itself(self):
        """R46-CF-1. What vouches for a list, one by one: here nothing else says that the row is missing."""
        # the charge of a payment: a debit under way has no line of money
        x = Life()
        x.does('debit')
        x.hidden = {'ch_p0'}
        with self.assertRaisesRegex(r.Short, 'is short'):
            look(x)
        # what a charge says of itself
        for kind in ('refunds', 'disputes'):
            x, name = self.under_way(kind)
            x.hidden = {name}
            with self.assertRaisesRegex(r.Short, 'is short', msg=kind):
                look(x)
            x.charges['ch_p0'].update(amount_refunded=0, disputed=False)  # the field is what asks, and nothing else
            look(x)
        # a page that Finance has made, and that is open
        x = Life()
        x.put('stripe_sessions', 'cs_known', invoice_id=ONE, status='open')
        x.sessions['cs_known'] = {'id': 'cs_known', 'client_reference_id': ONE, 'status': 'open', 'payment_intent': None, 'amount_total': DUE, 'created': x.at, 'expires_at': x.at + 86400}
        look(x)
        x.hidden = {'cs_known'}
        with self.assertRaisesRegex(r.Short, 'is short'):
            look(x)
        # a payment that Finance has booked
        x = Life()
        x.does('page')
        self.assertIn(('payment_intents', 'pi_p0'), set(r.witnesses(x.books(), {})))

    def test_a_page_that_is_paid_while_the_lists_are_read(self):
        """It was open when its list came; the payment that is read later carries the mark, and its page is asked for. The answer counts, and not the row of a moment ago."""
        x = Life()
        x.heard, x.known = False, 'issued'
        x.does('page')
        want, real = says(look(x)), x.answer
        was = {**x.sessions['cs_p0'], 'status': 'open', 'payment_intent': None}
        x.answer = lambda path, q: {'object': 'list', 'data': [was], 'has_more': False} if path == '/v1/checkout/sessions' and 'payment_intent' not in q else real(path, q)
        self.assertEqual(says(look(x)), want)
        self.assertTrue(release.no_page(look(x)['invoices'][ONE]))

    def test_the_mark_of_the_other_company(self):
        """Both companies may use one form of name; only a payment of this one stands for a page of ours."""
        for entity in ('zbm', 'zbc'):
            x = Life()
            x.does('page')
            del x.sessions['cs_p0']
            real = x.payment_intents
            x.payment_intents = lambda: {n: {**v, 'metadata': {'invoice_id': ONE, 'entity': entity}} if n == 'pi_p0' else v for n, v in real().items()}
            self.assertEqual('pi_p0' in x.stripe().sessions, entity == 'zbm')

    def test_each_field_that_can_change_is_compared(self):
        """Checker 22 on e92fe1fc: a list lags in any one of them."""
        row = {'id': 'x', 'status': 'succeeded', 'amount': 5, 'amount_refunded': 0, 'disputed': False, 'balance_transaction': 'txn_1', 'failure_balance_transaction': None, 'balance_transactions': [{'id': 'txn_1'}]}
        self.assertEqual(r.Stripe.says(row), r.Stripe.says({**row, 'balance_transaction': {'id': 'txn_1'}, 'metadata': {'x': 1}}))
        for k, v in (('status', 'failed'), ('amount', 6), ('amount_refunded', 5), ('disputed', True), ('balance_transaction', 'txn_2'), ('failure_balance_transaction', 'txn_2'), ('balance_transactions', [{'id': 'txn_1'}, {'id': 'txn_2'}])):
            self.assertNotEqual(r.Stripe.says(row), r.Stripe.says({**row, k: v}), k)

    def test_money_that_was_seen_is_never_gone(self):
        """S3. A held name was judged by a payment, and Stripe knows neither it nor its page any more: the name stays, the row says why, and the comparison goes on for all others."""
        x = Life()
        x.does('debit')
        x.before = look(x)
        for name in ('ch_p0', 'cs_p0'):
            (x.charges if name in x.charges else x.sessions).pop(name)
        x.marks.clear()
        got = look(x)
        self.assertEqual((bool(release.no_page(got['invoices'][ONE])), [p['why'] for p in got['pages']]), (True, [D0]))
        self.assertIn('does not know any more', str(got['pages'][0]['facts']))
        x.before = got
        self.assertTrue(release.no_page(look(x)['invoices'][ONE]))

    def test_a_suspicion_that_the_answer_does_not_bear_out(self):
        """S1. A field of Stripe names more than there is: Stripe is asked for the thing itself, and if that agrees with the list it goes on. Else one old refund would stop every comparison of all clients."""
        x = Life()
        for step in ('page', ('refund', 'p0'), ('refund fails', 'p0')):
            x.does(step)
        x.charges['ch_p0'].update(amount_refunded=DUE, disputed=True)
        self.assertEqual([p['why'] for p in look(x)['pages']], [D0])
        real = x.payment_intents
        x.payment_intents = lambda: {n: {**v, 'latest_charge': 'ch_nobody'} for n, v in real().items()}
        self.assertEqual([p['why'] for p in look(x)['pages']], [D0])

    def test_born_while_it_reads(self):
        """S2. A page is paid between two lists: that is no short list."""
        x = Life()
        x.does('debit')
        real, born = x.answer, []

        def answer(path, q):
            if path == '/v1/payment_intents' and not born:
                born.append(1)
                n = 'p9'
                x.sessions['cs_' + n] = {'id': 'cs_' + n, 'client_reference_id': OTHER, 'status': 'complete', 'payment_intent': 'pi_' + n, 'amount_total': DUE, 'created': 1 << 40, 'expires_at': 1 << 40}
                x.charges['ch_' + n] = {**x.charges['ch_p0'], 'id': 'ch_' + n, 'payment_intent': 'pi_' + n, 'created': 1 << 40}
                x.marks['pi_' + n] = OTHER
            return real(path, q)
        x.answer = answer
        look(x)
        self.assertTrue(born)


class TwoLooks(unittest.TestCase):
    def test_a_disagreement_after_a_short_list(self):
        """Checker 22, 5. The list is short at the first look, and whole at the next: a disagreement counts only if it stands at two looks that are whole."""
        no = r.Refused('books and Stripe disagree')
        no.accept = 'a' * 64
        for answers, good in (([r.Short('short; ask again'), no, 'fine'], True), ([r.Short('short; ask again'), no, no], False), ([no, r.Short('short; ask again'), 'fine'], True)):
            left = list(answers)

            def compare(*a):
                said = left.pop(0)
                if isinstance(said, Exception):
                    raise said
                return said
            with patch.object(recovery_controller, 'books_of', lambda *a: NS(until='x')), patch.object(recovery_controller, 'compare', compare), patch.object(recovery_controller, 'account', lambda *a: None), patch.object(recovery_controller.time, 'sleep', lambda n: None):
                ask = lambda: recovery_controller.judged(None, None, {'account': 'a', 'mode': 'TEST'}, 1, lambda: 1, 'none')[1]
                if good:
                    self.assertEqual(ask(), 'fine')
                else:
                    with self.assertRaisesRegex(Exception, 'disagree'):
                        ask()
            self.assertEqual(left, [])


class GivenUp(unittest.TestCase):
    """P1. cold_front gives a request up after its own time, and the service works on. It is through when its whole answer is here, or after LATE."""

    def test_a_request_without_a_whole_answer(self):
        goes_on, whole = threading.Event(), []

        class Slow(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                if self.path == '/slow':
                    self.connection.shutdown(socket.SHUT_RDWR)  # as far as the door can see, the same as its deadline
                    return
                goes_on.wait(20)
                self.send_response(200)
                self.send_header('Content-Length', '2')
                self.end_headers()
                self.wfile.write(b'{}')

            def log_message(self, *a):
                pass
        service = ThreadingHTTPServer(('127.0.0.1', 0), Slow)
        self.addCleanup(service.server_close)
        threading.Thread(target=service.serve_forever, daemon=True).start()
        self.addCleanup(service.shutdown)
        front = cold_front.Front({'finance': service.server_port})
        self.addCleanup(front.stop)
        front.open()

        def post(path):
            conn = http.client.HTTPConnection('127.0.0.1', front.ports['finance'], timeout=20)
            conn.request('POST', path, b'{}')
            whole.append(conn.getresponse().status)
            conn.close()
        quick = threading.Thread(target=post, args=('/quick',))
        quick.start()
        while not front.dispatched:
            pass
        self.assertFalse(front.since(front.passed))
        goes_on.set()
        quick.join(20)
        while front.active:
            pass
        self.assertTrue(front.since(front.passed))
        post('/slow')
        while front.active:
            pass
        self.assertEqual(whole, [200, 503])
        self.assertFalse(front.since(front.passed))
        now = cold_front.time.monotonic()
        with patch.object(cold_front.time, 'monotonic', lambda: now + cold_front.LATE - 5):
            self.assertFalse(front.since(front.passed))
        with patch.object(cold_front.time, 'monotonic', lambda: now + cold_front.LATE + 5):
            self.assertTrue(front.since(front.passed))

    def test_the_bound_is_longer_than_what_finance_waits_for(self):
        """Its turn at Stripe, a call there, Legal or Compliance, and the Ledger: four times in a row."""
        src = pathlib.Path(__file__).resolve().parents[2] / 'services' / 'finance-py' / 'src'
        limits = [int(float(re.search(pattern, (src / name).read_text())[1])) for name, pattern in (('svc_stripe.py', r'^STRIPE_WAIT_S = (\d+)'.replace('^', '(?m:^)')), ('stripe_incoming.py', r'(?m:^)TIMEOUT_S = (\d+)'), ('clients.py', r'(?m:^)TIMEOUT_S = ([\d.]+)'), ('ledger.py', r'max\(self\._timeout, ([\d.]+)\)'))]
        self.assertGreater(cold_front.LATE, 4 * sum(limits))


class ToGiveBack(unittest.TestCase):
    """Order 11, for the whole report: everything that it says to give back for an invoice is together never more than what is here beyond what is due."""

    def most(self, x, got):
        told = sum(x.here(n[3:]) if c is None else c for n, c in advice_of(got).items())
        again = any(p['why'] == 'PAID_AND_OPEN_AGAIN' for p in got['pages'])  # a refund that somebody had decided, and that failed: it is made again, and the invoice stays open
        return told <= max(0, x.sum() - (0 if again else DUE)), told

    def test_both_payments(self):
        """R45-CF-2. Lost and won again; a second debit; a wire that the bank has taken back."""
        x = Life()
        for step in ('page', ('dispute', 'p0'), ('lost', 'p0'), 'debit', ('won', 'p0'), 'bank', ('settles', 'p1'), 'bank takes back'):
            self.assertIn(step, x.possible())
            x.does(step)
            got = look(x)
            self.assertEqual(self.most(x, got)[0], True, (step, x.sum(), got['surplus'], got['pages']))

    def test_random_lives(self):
        found, told = {}, 0
        for seed in range(5000, 8000):
            dice, x, steps = random.Random(seed), Life(), []
            first = ['debit', 'page', ('settles', 'p0')] if seed % 2 else ['page', ('dispute', 'p0'), ('lost', 'p0'), 'debit', ('won', 'p0')]
            for n in range(dice.randint(3, 14)):
                can = first[n:n + 1] or x.possible()
                if not can:
                    break
                steps.append(dice.choice(can))
                x.does(steps[-1])
            good, cents = self.most(x, look(x))
            told += bool(cents)
            if not good:
                found[seed] = (steps, cents, x.sum())
        self.assertFalse(found, '\n'.join(map(str, list(found.items())[:5])))
        self.assertGreater(told, 20)


class WhatNobodyMissed(unittest.TestCase):
    """Order 13: conditions of round 17 that could be taken out with everything green."""

    def test_many_clients(self):
        """Checker 22, 2: three times the clients, not nine times the work."""
        def takes(n):
            x = Life()
            for k in range(n):
                name = 'fin-inv-%026d' % k
                x.put('invoices', name, status='paid', client_id='c%d' % k, total='1500.00')
                x.pay('m%d' % k)
                x.sessions['cs_m%d' % k] = {'id': 'cs_m%d' % k, 'client_reference_id': name, 'status': 'complete', 'payment_intent': 'pi_m%d' % k, 'amount_total': DUE, 'created': x.at, 'expires_at': x.at + 86400}
                x.put('receipts', 'rct_m%d' % k, invoice_id=name, status='matched', amount='1500.00', stripe={'payment_intent': 'pi_m%d' % k})
                x.at += 60
            books, intents = x.books(), x.payment_intents()
            x.payment_intents = lambda: intents  # the stand-in makes them anew for each answer
            begun = time.process_time()
            r.compare(books, x.stripe(), 'acct_x', False, x.at + 60, r.SHOW, (), False, None)
            return time.process_time() - begun
        takes(50)
        few, many = min(takes(1000) for _ in range(2)), takes(3000)
        self.assertLess(many, 5 * few + .2)

    def test_money_that_only_fills_up_the_sum(self):
        x = Life()
        x.does('page')
        x.does(('refund a part', 'p0'))
        x.does('debit')
        x.charges['ch_p1']['amount'] = DUE - x.here('p0')
        self.assertEqual((x.finance(), look(x)['surplus']), ('paid', []))
        x.charges['ch_p1']['amount'] += 100
        self.assertEqual([p['payment'] for p in look(x)['surplus']], ['pi_p1'])

    def test_a_part_of_a_transfer_is_reversed(self):
        """Finance takes an entry that turns round only a part of another one. The rest of the money is still here."""
        x = Life()
        x.does('bank')
        x.book('corr|part', -50000, memo='F11a', reverses=x.rcts['rct_b1']['entry_id'], mine='1010')
        self.assertEqual(r.sums(x.books(), x.stripe(), [], x.at)[ONE]['bank'], DUE)


class Clocks(unittest.TestCase):
    """Orders 7 and 10: no time of one clock decides against an older one of itself."""

    def test_a_reading_after_a_clock_that_was_ahead(self):
        s = Shop(self)
        real = self.real
        with patch.object(after_recovery.time, 'time', lambda: 4_000_000_000):
            self.assertTrue(real(s, after_recovery.newer(s.c)))
        s.begins()
        first = after_recovery.newer(s.c)
        self.assertLess(first, 4_000_000_000_000)
        for n in range(2):
            self.assertTrue(real(s, after_recovery.newer(s.c)))

    def real(self, s, sample):
        recovery_controller_observation = OBSERVATION
        with patch('recovery_owner.native', lambda o, key: b'x' * 20000):
            return recovery_controller_observation(s.c, 'finance', 'finance-log', sample) == b'x' * 20000

if __name__ == '__main__':
    unittest.main()
