"""Round 18. One rule: a name leaves the door only by facts that are whole and of that moment; and what shuts is taken at once, always.

Whole: whatever row one of Stripe's lists lacks, the comparison is refused, or it says exactly what it would have said. Of that moment: a coordinator, a person and the door of Finance live through random histories together: money
comes, hours pass, somebody compares, somebody gives a word; and a page goes out only if, at the moment when the door opened, nothing of the money was here or under way, or a person had been shown exactly what was here.

Real: recovery_books, release, after_recovery, keep_report, the owner's side of the list (recovery_owner) and the door (money_hold). Stand-in: the books and the account of test_one_invoice_one_sum.Life, and the wire."""
import contextlib
import copy
import http.client
import json
import pathlib
import random
import re
import shutil
import socket
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import advice
import after_recovery
import cold_front
import money_hold
import recovery_books as r
import recovery_controller
import release
import schedule_state
from owner_wire import Refused, canonical
from recovery_owner import install
from test_one_invoice_one_sum import advice as advice_of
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
    return r.door(got), [(p['why'], p['invoice'], p['do'], p.get('facts')) for p in got['pages']], [(p['payment'], p['do']) for p in got['surplus']], [m['id'] for m in got['missing']], r.is_open(got)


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
        self.assertEqual((r.door(got)['all'], got['numbers'], [(p['why'], p['lost'], p['payment']) for p in got['pages']]), (True, [ONE], [('PAID_INVOICE_UNKNOWN', True, 'pi_p0')]))
        # N5: the word about it goes over to the real page, if Stripe lists that after all
        got['pages'][0]['settled'] = {'at': 1}
        x.sessions['cs_p0'], x.hidden = page, set()
        later = self.compares(x, books, got)
        self.assertEqual((r.door(later)['all'], [(p['page'], bool(p['settled'])) for p in later['pages']]), (False, [('cs_p0', True)]))

    def test_an_open_page_that_was_seen_once(self):
        """Finance does not know it, and nobody has paid: only the last look knows of it. Not listed: short. Stripe says that it does not exist: nobody can pay by it."""
        x = Life()
        x.heard, x.known = False, 'issued'
        x.does('an unknown page')
        got = look(x)
        self.assertEqual(r.door(got)['names'], [ONE])
        x.before, page = got, next(iter(x.sessions))
        x.hidden = {page}
        with self.assertRaisesRegex(r.Refused, GONE):
            look(x)
        del x.sessions[page]
        self.assertEqual(r.door(look(x))['names'], [])

    def test_money_that_was_seen_is_never_gone(self):
        """S3. A held name was judged by a payment, and Stripe knows neither it nor its page any more: the name stays, the row says why, and the comparison goes on for all others."""
        x = Life()
        x.does('debit')
        x.before = look(x)
        for name in ('ch_p0', 'cs_p0'):
            (x.charges if name in x.charges else x.sessions).pop(name)
        x.marks.clear()
        got = look(x)
        self.assertEqual((r.door(got)['names'], [p['why'] for p in got['pages']]), ([ONE], [D0]))
        self.assertIn('does not know any more', str(got['pages'][0]['facts']))
        x.before = got
        self.assertEqual(r.door(look(x))['names'], [ONE])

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


class Shop:
    """A business after a recovery: Life, its coordinator with its files, and the door of Finance."""

    def __init__(self, test, media=False, lost=False):
        """lost: Finance has never heard of the invoice, and its page is paid."""
        put = Life.put
        with patch.object(Life, 'put', lambda x, coll, key, **rec: None if lost and key == ONE else put(x, coll, key, **({'status': 'paid', 'client_id': 'other', 'total': '1500.00'} if coll == 'invoices' else {}), **rec) if key != ONE else put(x, coll, key, **rec)):
            self.x = Life(media)
        if lost:
            self.x.heard, self.x.known = False, 'issued'
            self.x.does('page')
            self.x.heard = True
        self.croot, self.froot = (pathlib.Path(test.enterContext(tempfile.TemporaryDirectory())) for _ in range(2))
        (self.croot / 'recovery-selection.json').write_bytes(canonical({'scope': {'account': 'acct_x', 'mode': 'TEST', 'accepted': 'none'}}))
        (self.croot / 'recovery-service-result.json').write_bytes(b'{}')
        (self.croot / after_recovery.YES).write_bytes(canonical({'yes_to': 'a' * 64, 'at': 1}))
        self.owner = NS(member='finance', boot='b', phase='OPEN', front=NS(opened=True, passed=0, since=lambda mark: True), child=NS(poll=lambda: None), source=self.froot, root=self.froot, env={}, dispatch=lambda *a: {'held_invoices': money_hold.says(self.froot)})
        install(self.owner)
        self.begins()
        self.during = lambda: None  # what happens after the comparison has read, and before its list is at the door
        self.now = lambda: 0
        test.enterContext(patch.object(recovery_controller, 'judged', self.judged))
        test.enterContext(patch.object(recovery_controller, 'observation', self.observation))
        test.enterContext(patch('provider_recovery.transport_from_key', lambda *_: None))
        test.enterContext(patch.object(after_recovery, 'again', lambda ask, *s: ask()))

    def begins(self):
        """Another coordinator on the same volume."""
        self.c = NS(root=self.croot, stripe_key='k', front=NS(opened=True), control_lock=threading.RLock(), doc={'boots': {'finance': 'b'}}, clients={'finance': NS(call=self.call)})

    def log(self):
        raw = b''.join(line + b'\n' for line in self.x.lines)
        (self.froot / 'fin_log.jsonl').write_bytes(raw)
        return raw

    def call(self, path, body):
        self.log()
        return json.loads(canonical(self.owner.dispatch(path, body)))

    def observation(self, co, member, key, sample):
        return self.log() if key == 'finance-log' else {} if key == 'held-asked' else None

    def judged(self, co, port, scope, sample, clock, accepted, until, named, before):
        books = self.x.books()
        report = r.compare(books, self.x.stripe(), 'acct_x', False, self.x.at + 60, accepted, named, False, before)
        self.during()
        return books, report

    def compares(self):
        after_recovery.compare_again(self.c)
        return self.c.check['state']

    def word(self, what, name, shown=None):
        release.works(self.c, [what, name, shown])
        return self.c.release

    def says(self, what, name):
        """He reads and confirms."""
        said = self.word(what, name)
        return self.word(what, name, said['sha256']) if said['state'] == 'SHOWN' else said

    def page(self, name=ONE):
        """Does whoever asks get a page?"""
        said = money_hold.refuses(self.froot)('POST', '/fin/v1/invoices/%s/stripe-checkout' % name)
        return type(said) is not tuple

    def looks(self):
        with contextlib.suppress(Refused):
            after_recovery.names_stand(self.c, self.call('/status', {'member': 'finance', 'boot': 'discover'})['held_invoices'])


class OfThatMoment(unittest.TestCase):
    def shop(self, *steps, media=False):
        s = Shop(self, media)
        for step in steps:
            s.x.does(step)
        self.assertEqual(s.compares(), 'COMPARED')
        return s

    def test_the_rest_came_since_the_last_look(self):
        """R45-NEM-1. A part is here; the rest comes; then the word: what he is shown is of that moment, and the door stays shut."""
        s = self.shop('a part by bank', 'a part by bank')
        s.x.does('a part by bank')
        said = s.word('release', ONE)
        self.assertEqual(said['shown']['numbers']['bank'], DUE)
        self.assertEqual((s.word('release', ONE, said['sha256'])['state'], s.page()), ('DONE', False))

    def test_money_comes_between_the_showing_and_the_word(self):
        for step in ('a part by bank', 'debit'):
            s = self.shop('a part by bank', 'a part by bank')
            sha = s.word('release', ONE)['sha256']
            s.x.does(step)
            said = s.word('release', ONE, sha)
            self.assertNotEqual(said['state'], 'DONE', step)
            self.assertFalse(s.page())

    def test_money_comes_between_the_comparison_of_the_word_and_the_door(self):
        """The log of Finance has it, and that comparison does not: it stays shut, and the next comparison says it."""
        for step in ('a part by bank', 'page'):
            s = self.shop('a part by bank', 'a part by bank')
            sha, late = s.word('release', ONE)['sha256'], [step]
            s.during = lambda: late and s.x.does(late.pop())
            said = s.word('release', ONE, sha)
            self.assertFalse(s.page(), (step, said))

    def test_the_words_when_nothing_can_be_compared(self):
        """Nothing is let out, and he hears why and what to do. To take a word back needs neither Stripe nor the log."""
        s = self.shop('a part by bank')
        self.assertEqual(s.says('release', ONE)['state'], 'DONE')
        s.x.hidden = set(s.x.txns)
        s.x.pay('c8', book=False)
        s.x.hidden = {'txn_1'}
        self.assertEqual(s.says('release-undo', ONE)['state'], 'DONE')
        self.assertFalse(s.page())
        said = s.word('release', ONE)
        self.assertEqual((said['state'], s.page()), ('REFUSED', False))
        self.assertIn('that could not be done: ' + advice.SHORT, said['why'])
        s.x.hidden, s.c.stripe_key = set(), None
        self.assertIn(advice.GIVE_KEY[:40], s.word('release', ONE)['why'])

    def test_the_next_comparison_comes_soon(self):
        """N4. Whoever is held only because something moved waits minutes and not a day; also after a restart of the coordinator, and after a comparison that was refused an hour ago."""
        s = self.shop('a part by bank')
        sha, late = s.word('release', ONE)['sha256'], ['a part by bank']
        s.c.watch_refused = int(time.time())
        s.during = lambda: late and s.x.does(late.pop())
        self.assertEqual(s.word('release', ONE, sha)['next'], advice.MONEY_CAME)
        for restart in (False, True):
            if restart:
                s.begins()
            begun, now = [], int(time.time())
            with patch.object(after_recovery, 'begins', lambda c, work: begun.append(work)):
                after_recovery.watch(s.c, now)
                self.assertEqual(begun, [])
                after_recovery.watch(s.c, now + after_recovery.SOON + 2)
                self.assertEqual(len(begun), 1, restart)

    def test_finance_comes_back_without_its_list(self):
        """Checker 22, 7. Between ``settled`` and the second look: the door is shut for all until that has been done."""
        s = Shop(self, lost=True)
        s.x.put('invoices', OTHER, client_id='acme', status='issued', total='1500.00')
        s.compares()
        sha = s.word('settled', 'pi_p0')['sha256']
        with patch.object(release, 'came_between', side_effect=Refused('public recovery must stay closed')):
            self.assertEqual(s.word('settled', 'pi_p0', sha)['state'], 'IN_FORCE')
        (s.froot / money_hold.NAMED).unlink()
        after_recovery.names_stand(s.c)
        self.assertFalse(s.page(OTHER))
        self.assertTrue(money_hold.named(s.froot)['all'])
        InsideFinance.looks(None, s)
        self.assertEqual((money_hold.named(s.froot)['all'], s.page(OTHER)), (False, False))

    def test_money_of_nobody_while_he_says_settled(self):
        """Checker 22, 1. Before the yes nothing is compared by itself: what he is told to do ends it."""
        s = Shop(self, lost=True)
        (s.croot / after_recovery.YES).unlink()
        s.compares()
        sha, late = s.word('settled', 'pi_p0')['sha256'], [1]
        s.during = lambda: late and (late.clear(), s.x.put('receipts', 'rct_n', invoice_id=None, status='unapplied', amount='12.00', stripe={'payment_intent': 'pi_n'}))
        said = s.word('settled', 'pi_p0', sha)
        self.assertEqual((said['state'], said['next']), ('IN_FORCE', advice.IN_FORCE))
        self.assertIn('recovery check, and after that it is in force', said['next'])
        InsideFinance.looks(None, s)
        self.assertTrue(money_hold.named(s.froot)['all'])
        with patch.object(after_recovery.time, 'time', lambda real=time.time: real() + 700):
            row, = [n for n in after_recovery.about_names(s.c, {}) if n['word'] == 'THE_SECOND_LOOK_IS_WAITED_FOR']
        mail = []
        schedule_state.Schedule.notice(lambda key, epoch, error, *lines, **k: mail.extend(lines), 'x', {**row, 'since': 1})
        self.assertIn(advice.COMPARES_ANEW, ' '.join(mail))
        self.assertNotIn('done by itself', ' '.join(mail))
        self.assertEqual((s.compares(), money_hold.named(s.froot)['all']), ('COMPARED', False))

    def test_the_second_look_shuts_nobody(self):
        """N3. Whoever the door does not hold stays free, whatever is written about him meanwhile; only the next comparison judges that."""
        s = Shop(self, lost=True)
        for name in (OTHER, LOST):
            s.x.put('invoices', name, client_id='acme', status='issued', total='1500.00')
        s.compares()
        self.assertEqual(s.says('release', OTHER)['state'], 'DONE')
        late, sha = [1], s.word('release', LOST)['sha256']
        s.during = lambda: late and (late.clear(), [s.x.put('receipts', 'rct_' + n[-1], invoice_id=None, reference_token=n, status='unapplied', amount='12.00') for n in (OTHER, LOST)])
        self.assertEqual(s.word('release', LOST, sha)['next'], advice.MONEY_CAME)
        self.assertEqual((after_recovery.report(s.croot)['since'], s.page(OTHER), s.page(LOST)), ([LOST], True, False))
        self.assertIn(LOST, money_hold.named(s.froot)['no_void'])  # money of it may just have come

    def test_the_look_waits_for_nobody(self):
        """Checker 22, 6. It reports to the observer as well: a request that brought no answer does not hold it up."""
        s = self.shop('a part by bank')
        s.owner.front = Front()
        s.owner.front.lets_in()
        s.x.does('a part by bank')
        with patch.object(after_recovery, 'again', AGAIN):
            value = after_recovery.report(s.croot)
            recovery_controller.keep_report(s.croot, {**value, 'since': [OTHER]})
            begun = time.monotonic()
            InsideFinance.looks(None, s)
            s.begins()
            InsideFinance.looks(None, s)
            self.assertLess(time.monotonic() - begun, 5)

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

    def test_random_lives(self):
        """Everything in any order. What the door lets out is laid beside what was true when it opened."""
        for seed in range(250):
            dice = random.Random(seed)
            s, path, allowed = Shop(self), [], False
            for _ in range(dice.randint(4, 12)):
                x = s.x
                can = [*x.possible(), *['compare'] * 2, 'release', 'release-undo', 'a new coordinator', 'look', *['short'] * bool(x.sessions)]
                step = dice.choice(can)
                path.append(step)
                was = s.page()
                if step == 'compare':
                    s.compares()
                elif step in ('release', 'release-undo'):
                    first = s.word(step, ONE)
                    if dice.random() < .5 and x.possible():
                        path.append(more := dice.choice(x.possible()))
                        x.does(more)
                        was = s.page()
                    if first['state'] == 'SHOWN':
                        if dice.random() < .3:
                            late = [dice.choice([p for p in x.possible() if p != 'debit'] or ['an unknown page'])]  # a debit that begins in these seconds: Finance knows no more of it than of a page that is open (INTERFACE 4j)
                            path += late
                            s.during = lambda late=late: late and x.does(late.pop())
                        s.word(step, ONE, first['sha256'])
                        s.during = lambda: None
                elif step == 'a new coordinator':
                    s.begins()
                elif step == 'look':
                    s.looks()
                elif step == 'short':
                    x.hidden = {dice.choice(sorted(x.sessions))}
                    s.compares()
                    x.hidden = set()
                else:
                    x.does(step)
                    continue  # money that comes while the door is open is no fault of the door; the next look sees it
                if s.page() and not was and x.finance() != 'paid':
                    here, most = x.sum(), x.sum() + DUE * sum(p['under_way'] for p in x.paid.values())
                    looked = after_recovery.report(s.croot).get('looked', {}).get(ONE, {}).get('facts')
                    shown = looked and looked['stripe'] + looked['bank'] == here
                    self.assertTrue(most == 0 or shown and most < DUE, (seed, path, here, most, looked))
            shutil.rmtree(s.croot, ignore_errors=True)
            shutil.rmtree(s.froot, ignore_errors=True)


class AtTheDoor(unittest.TestCase):
    """M: the owner of Finance and the list."""

    def setUp(self):
        self.s = Shop(self)
        self.turn = 10

    def tells(self, end=None, **more):
        """-> was it taken whole?"""
        self.turn += 1
        listed = {**money_hold.NOTHING, 'turn': self.turn, **more}
        try:
            recovery_controller.hold_names(self.s.c, lambda **b: self.s.call('/submit', {'member': 'finance', 'boot': 'b', **b}), listed, end or r.end_of(self.s.log()))
            return True
        except Refused:
            return False

    def has(self):
        return money_hold.named(self.s.froot)

    def test_what_shuts_is_taken_at_once(self):
        """B1, N1. Every field, and of each both directions. A list that was read too long ago shuts all the same, with the turn of the one before; and opens nothing, in no field."""
        full = {'names': [ONE], 'no_void': [ONE], 'buys': ['b1'], 'numbers': [LOST], 'all': True}
        old = r.end_of(self.s.log())
        self.assertTrue(self.tells(old, **full))  # only shuts
        for k, v in full.items():
            self.assertTrue(self.tells(**full))
            self.s.x.does('a part by bank')  # money moved since
            less = {n: x for n, x in full.items() if n != k}
            more = {**less, 'names': [*less.get('names', ()), OTHER]}
            turn = self.turn
            self.assertFalse(self.tells(old, **more), k)
            self.assertEqual((self.has()[k], OTHER in self.has()['names'], self.has()['turn']), (sorted([ONE, OTHER]) if k == 'names' else v, True, turn), k)
            self.assertTrue(self.tells(**more), k)
            self.assertEqual(self.has()[k], False if k == 'all' else [OTHER] if k == 'names' else [])
            self.assertTrue(self.tells(**money_hold.NOTHING | {'turn': 0}) or True)
        # free: who is held by neither
        self.assertTrue(self.tells(all=True, free=[OTHER]))
        self.s.x.does('a part by bank')
        self.assertFalse(self.tells(old, all=True, free=[ONE]))
        self.assertEqual((self.has()['all'], self.has()['free']), (True, []))

    def test_what_moves_money_and_what_does_not(self):
        """B5, N3. After such a line nothing opens; after others it does. A hold that the daily job reads again, a page that is only open, and a break that is closed move nothing."""
        x = self.s.x
        x.does('page')
        x.put('breaks', 'brk_old', leg='compliance_hold', status='open')
        x.put('receipts', 'rct_u', receipt_id='rct_u', amount='5.00', invoice_id=None, status='unapplied', stripe={'payment_intent': 'pi_u'})
        cases = {
            'a receipt of nobody': (('receipts', 'rct_n', {'invoice_id': None, 'status': 'unapplied', 'amount': '12.00', 'stripe': {'payment_intent': 'pi_n'}}), False),
            'a receipt that changes': (('receipts', 'rct_u', {'invoice_id': None, 'status': 'refunded', 'amount': '5.00', 'stripe': {'payment_intent': 'pi_u'}}), False),
            'a dispute': (('stripe_disputes', 'du_1', {'payment_intent': 'pi_p0', 'status': 'needs_response'}), False),
            'a page that is done': (('stripe_sessions', 'cs_9', {'invoice_id': ONE, 'status': 'complete', 'payment_intent': 'pi_9'}), False),
            'a new invoice': (('invoices', OTHER, {'client_id': 'c', 'total': '1.00', 'status': 'issued'}), False),
            'a new break': (('breaks', 'brk_new', {'leg': 'stripe_refund_reversed', 'receipt_id': 'rct_p0', 'status': 'open'}), False),
            'a page that is only open': (('stripe_sessions', 'cs_8', {'invoice_id': ONE, 'status': 'open'}), True),
            'a hold that is read again': (('breaks', 'brk_old', {'leg': 'compliance_hold', 'status': 'open', 'checked_at': 'x'}), True),
            'an entry by hand': (None, False),
            'an invoice that is there': (('invoices', ONE, {'client_id': 'c', 'total': '1.00', 'status': 'paid'}), True),
        }
        for name, (put, opens) in cases.items():
            self.assertTrue(self.tells(names=[ONE]), name)
            end = r.end_of(self.s.log())
            x.put(put[0], put[1], **put[2]) if put else x.book('corr|by-hand', 100, mine='1010')
            self.assertEqual(self.tells(end), opens, name)

    def test_a_lower_number_opens_nothing(self):
        """Order 10: whoever sends it, and however fresh its facts are. It shuts, and the number here stays."""
        self.assertTrue(self.tells(names=[ONE], all=True))
        top, self.turn = self.turn, 3
        self.assertFalse(self.tells(names=[OTHER]))
        self.assertEqual((self.has()['names'], self.has()['all'], self.has()['turn']), ([ONE, OTHER], True, top))
        self.assertFalse(self.tells(names=[ONE, OTHER, LOST], all=True))
        self.assertEqual((self.has()['names'], self.has()['turn']), ([ONE, OTHER, LOST], top))
        self.turn = top
        self.assertTrue(self.tells(names=[OTHER]))

    def test_another_log_or_none_opens_nothing(self):
        for end in ('0-', '1-' + 'a' * 64, 'x', None):
            self.assertTrue(self.tells(names=[ONE]))
            self.s.x.does('a part by bank')
            self.assertEqual(self.tells(end), end is None, end)


class Front(NS):
    """The counting of cold_front, without the wire."""

    def __init__(self):
        super().__init__(opened=True, passed=0, under_way=set())

    def lets_in(self):
        self.passed += 1
        self.under_way.add(self.passed)
        return self.passed

    def since(self, mark):
        return not any(n <= mark for n in self.under_way)


class InsideFinance(unittest.TestCase):
    """Order 6: whoever orders while the opening list arrives was let in before it."""

    def shop(self):
        s = Shop(self, lost=True)
        s.owner.front = Front()
        self.assertEqual(s.compares(), 'COMPARED', s.c.check)
        self.assertTrue(money_hold.named(s.froot)['all'])
        s.x.heard = True
        return s

    def test_a_slow_and_a_quick_order(self):
        for quick in (True, False):
            with self.subTest(quick=quick):
                s = self.shop()
                sha = s.word('settled', 'pi_p0')['sha256']
                mine = s.owner.front.lets_in()
                order = lambda: (s.x.put('invoices', OTHER, client_id='acme', status='issued', total='1500.00'), s.owner.front.under_way.discard(mine))
                s.during = order if quick else lambda: None
                said = s.word('settled', 'pi_p0', sha)
                if not quick:
                    self.assertNotEqual(said['state'], 'DONE')
                    for _ in range(3):  # as long as it is inside, nothing opens
                        self.looks(s)
                        self.assertFalse(s.page(OTHER))
                    order()
                    self.looks(s)
                self.assertFalse(s.page(OTHER))
                self.assertEqual(r.held_by_name(after_recovery.report(s.croot))[OTHER]['for'], ['cs_p0'])
                self.assertEqual(money_hold.named(s.froot)['all'], False)
                s.x.put('invoices', 'fin-inv-' + 'C' * 26, client_id='acme', status='issued', total='1500.00')
                self.assertTrue(s.page('fin-inv-' + 'C' * 26))  # ordered after the word

    def looks(self, s):
        with contextlib.suppress(Refused):
            after_recovery.at_the_look(s.c, s.call('/status', {'member': 'finance', 'boot': 'discover'})['held_invoices'])
        if s.c.__dict__.get('check_worker'):
            s.c.check_worker.join(20)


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


class Unheard(unittest.TestCase):
    """Order 8. Finance shows it paid, and what stands at Stripe would open it: a name falls only if Finance has heard everything, line by line."""

    def twins(self, steps, late, media=False):
        """The same life twice: one Finance hears all, the other has not heard the last steps when the comparison is made."""
        hears, deaf = Life(media), Life(media)
        for n, step in enumerate(steps):
            if n == len(steps) - late:
                deaf.before = look(deaf)
                deaf.heard, deaf.known = False, deaf.inv['status']
            hears.does(step)
            deaf.does(step)
        return hears, look(deaf)

    def test_the_known_ones(self):
        for name, late, steps in (('a refund', 1, ['debit', 'page', ('settles', 'p0'), ('refund', 'p1')]), ('a dispute that is lost', 1, ['debit', 'page', ('settles', 'p0'), ('dispute', 'p1'), ('lost', 'p1')]),
                                  ('a dispute of which nothing was heard', 2, ['debit', 'page', ('settles', 'p0'), ('dispute', 'p1'), ('lost', 'p1')]),
                                  ('made again, one heard', 1, ['page', ('refund', 'p0'), 'bank', ('refund fails', 'p0'), ('refund', 'p0')]), ('a pair that hides itself', 2, ['page', ('refund under way', 'p0'), 'bank', ('refund fails', 'p0'), ('refund', 'p0')]),
                                  ('a dispute withdrawn and begun anew', 2, ['debit', 'page', ('settles', 'p0'), ('dispute', 'p1'), ('won', 'p1')])):
            hears, got = self.twins(steps, late)
            if hears.finance() == 'paid' and 'withdrawn' not in name:
                self.fail(name)
            self.assertIn(ONE, r.door(got)['names'], name)

    def test_random_lives(self):
        found, opened = {}, 0
        for seed in range(700):
            steps, media, _, _ = history(seed)
            for late in (1, 2, 3):
                if late >= len(steps) or any('bank' in str(step) for step in steps[-late:]):  # that is Finance's own word, and not one of Stripe
                    continue
                try:
                    hears, got = self.twins(steps, late, media)
                except (KeyError, StopIteration, AttributeError):
                    continue  # a step that Finance's hearing made possible
                if hears.finance() == 'issued' and hears.sum() >= DUE:
                    opened += 1
                    if not r.is_held(r.door(got), ONE):
                        found.setdefault(str(steps[-late:]), (seed, steps, late, media))
        self.assertFalse(found, '\n'.join(map(str, found.values())))
        self.assertGreater(opened, 50)

    def test_a_refund_that_somebody_has_booked_by_hand(self):
        """Nothing is missing then, but its event can still come, and opens the invoice: the hold does not hang on who has booked it."""
        x = Life()
        for step in ('debit', 'page', ('settles', 'p0')):
            x.does(step)
        x.heard, x.known = False, 'paid'
        x.does(('refund', 'p1'))
        x.at += 60
        x.book('corr|by-hand', -DUE)
        got = look(x)
        self.assertEqual((got['missing'], [d['may_come_later'] for d in got['by_hand']], got['unheard']), ([], [True], [ONE]))
        self.assertIn(ONE, r.door(got)['names'])

    def test_a_refund_that_has_no_line_yet(self):
        """It is under way at Stripe and moves no money there yet. When Finance hears it, it opens the invoice."""
        x = Life()
        x.does('page')
        x.heard, x.known = False, 'paid'
        x.does(('refund under way', 'p0'))
        refund = x.refunds[x.paid['p0']['re'][0]]
        x.txns.pop(refund['balance_transaction'])
        refund['balance_transaction'] = None
        got = look(x)
        self.assertEqual((got['unheard'], got['missing'], r.door(got)['names']), ([ONE], [], [ONE]))

    def test_what_was_heard_is_held_no_longer(self):
        """The same lives when Finance has heard all: a paid invoice is not held for a line that is in the books."""
        x = Life()
        for step in ('page', ('refund', 'p0'), 'bank'):
            x.does(step)
        self.assertEqual((look(x)['unheard'], x.finance()), ([], 'paid'))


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

    def test_who_has_an_ordinary_debit_is_not_named(self):
        """Whoever asked for a page while his debit is under way waits for no word of ours (INTERFACE 4i)."""
        finance = {'invoices': {n: {'client_id': 'acme', 'total': '1500.00', 'status': 'issued'} for n in (ONE, OTHER)}}
        s = Shop(self)
        s.compares()
        for asked in ({ONE: [1, 2], OTHER: [1, 2]}, None):
            with patch.object(recovery_controller, 'observation', lambda *a: asked), patch.object(after_recovery, 'door', lambda report: {**money_hold.NOTHING, 'names': [ONE, OTHER]}):
                got = after_recovery.asked_in_vain(s.c, finance, {'quiet': [ONE]} if asked else None) if asked else None
                if not asked:
                    with patch.object(after_recovery, 'report', lambda root: {'quiet': [ONE]}):
                        got = after_recovery.asked_in_vain(s.c, finance)
            self.assertEqual([i['invoice'] for i in got['asked']], [OTHER])

    def test_a_yes_names_the_numbers_and_the_names(self):
        s = Shop(self)
        s.x.does('a part by bank')
        s.compares()
        value = after_recovery.report(s.croot)
        row, = value['pages']
        self.assertEqual(len({r.yes_to(v) for v in (value, {**value, 'pages': [{**row, 'facts': {**row['facts'], 'bank': 1}}]}, {**value, 'more_held': [OTHER]})}), 3)

    def test_numbers_and_a_lost_payment(self):
        """Its numbers do not add up, and a payment stands that may be for the same work: he reads both questions, and his word answers both."""
        s = Shop(self, lost=True)
        s.x.put('invoices', OTHER, client_id='acme', status='issued', total='1500.00')
        s.x.put('receipts', 'rct_t', receipt_id='rct_t', amount='500.00', invoice_id=None, status='unapplied', reference_token=OTHER)
        s.compares()
        shown = s.word('release', OTHER)
        read = shown['shown']['read']
        self.assertTrue(advice.ARE_THE_NUMBERS_RIGHT in read and advice.IS_IT_THE_SAME_WORK in read, read)
        self.assertEqual(s.word('release', OTHER, shown['sha256'])['state'], 'DONE')
        got = after_recovery.report(s.croot)
        self.assertEqual((list(got['looked']), got['released'], s.page(OTHER)), ([OTHER], [OTHER], True))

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
        s.owner.source = s.froot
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

    def test_the_number_at_the_door_never_falls(self):
        """R45-SPLIT-1: two older volumes of the coordinator, one after the other, before anything is compared."""
        s = Shop(self, lost=True)
        keep = {}

        def copy_of(name):
            keep[name] = {p.name: p.read_bytes() for p in s.croot.iterdir() if p.is_file()}
        s.compares()
        copy_of('V1')
        s.says('settled', 'pi_p0')
        copy_of('V2')
        s.says('settled-undo', 'pi_p0')
        top = money_hold.named(s.froot)['turn']
        s.x.put('invoices', OTHER, client_id='acme', status='issued', total='1500.00')
        for name in ('V1', 'V2', 'V1', 'V2'):
            for p in [p for p in s.croot.iterdir() if p.is_file()]:
                p.unlink()
            for n, raw in keep[name].items():
                (s.croot / n).write_bytes(raw)
            s.begins()
            for _ in range(3):
                InsideFinance.looks(None, s)
                self.assertGreaterEqual(money_hold.named(s.froot)['turn'], top, name)
                self.assertFalse(s.page(OTHER), name)
        self.assertEqual(s.compares(), 'COMPARED')
        self.assertEqual(s.says('settled', 'pi_p0')['state'], 'DONE')


class TheReport(unittest.TestCase):
    """What the coordinator writes, and what it reads at the door."""

    def lost(self):
        s = Shop(self, lost=True)
        s.x.put('invoices', OTHER, client_id='acme', status='issued', total='1500.00')
        s.compares()
        return s

    def test_an_undo_lets_nobody_out(self):
        """B2. Released while the payment stood; the payment is settled; that is taken back: nobody is free by the old word."""
        s = self.lost()
        self.assertEqual(s.says('release', OTHER)['state'], 'DONE')
        self.assertTrue(s.page(OTHER))
        self.assertEqual(s.says('settled', 'pi_p0')['state'], 'DONE')
        self.assertFalse(s.page(OTHER))
        self.assertEqual(s.says('settled-undo', 'pi_p0')['state'], 'DONE')
        self.assertFalse(s.page(OTHER))

    def test_a_list_that_cannot_be_read_is_not_none(self):
        """R45-BLA-2. Once: it is asked again. For good: nothing older takes its place."""
        for times in (1, 99):
            s, left = self.lost(), [times]
            s.says('settled', 'pi_p0')
            s.begins()
            real = s.c.clients['finance'].call

            def call(path, body):
                said = real(path, body)
                if path == '/status' and left[0]:
                    left[0] -= 1
                    return {**said, 'held_invoices': None}
                return said
            s.c.clients['finance'].call = call
            with patch.object(after_recovery, 'again', lambda ask, *t: AGAIN(ask, .6)):
                InsideFinance.looks(None, s)
                self.assertFalse(after_recovery.report(s.croot).get('one_copy'))
                s.c.unread = getattr(s.c, 'unread', 0) - 31  # for half a minute it is asked again at each look
                InsideFinance.looks(None, s)
            self.assertEqual(bool(after_recovery.report(s.croot).get('one_copy')), times == 99)

    def test_the_disk_fails_in_the_middle_of_a_word(self):
        """R45-BLA-3. The first copy is written; the second and every read after it fail: nobody knows, and that is what he hears."""
        s = self.lost()
        sha, bad = s.word('release', OTHER)['sha256'], []
        publish, copies = recovery_controller.publish, after_recovery.copies_of_the_report

        def writes(path, raw):
            if bad and path.name in recovery_controller.REPORTS:
                raise OSError(5, 'x')
            publish(path, raw)
            if path.name in recovery_controller.REPORTS and armed:
                bad.append(1)
        armed = []
        real_keep = recovery_controller.keep_report

        def keeps(root, value, above=0):
            if value.get('released') or value.get('let_go'):
                armed.append(1)
            return real_keep(root, value, above)
        with patch.object(recovery_controller, 'publish', writes), patch.object(recovery_controller, 'keep_report', keeps), patch.object(after_recovery, 'copies_of_the_report', lambda root: dict.fromkeys(recovery_controller.REPORTS, False) if bad else copies(root)):
            said = s.word('release', OTHER, sha)
        self.assertEqual((said['state'], said['why']), ('REFUSED', advice.NOT_KNOWN))
        self.assertEqual((s.word('release', OTHER, sha)['state'], s.page(OTHER)), ('DONE', True))  # as he is told: the same command, when the volume can be read

    def test_a_door_that_stays_shut_is_told(self):
        """S5. Its list is not that of the report, and nothing heals it without a key."""
        s = self.lost()
        s.says('settled', 'pi_p0')
        s.c.stripe_key = None
        s.x.put('receipts', 'rct_n', invoice_id=None, status='unapplied', amount='12.00', stripe={'payment_intent': 'pi_n'})
        money_hold.name(s.froot, {**money_hold.named(s.froot), 'names': ['fin-inv-' + 'Z' * 26]})
        told = lambda: [n for n in after_recovery.about_names(s.c, {}) if n['word'] == 'THE_SECOND_LOOK_IS_WAITED_FOR']
        InsideFinance.looks(None, s)
        self.assertEqual(told(), [])
        s.c.differs -= 700
        s.c.look_why = None
        InsideFinance.looks(None, s)
        self.assertEqual([(n['what'], n['limit']) for n in told()], [(advice.NO_KEY, 1)])
        s.c.stripe_key = 'k'
        self.assertEqual(s.compares(), 'COMPARED')
        InsideFinance.looks(None, s)
        self.assertEqual(told(), [])


if __name__ == '__main__':
    unittest.main()
