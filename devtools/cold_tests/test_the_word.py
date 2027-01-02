"""The words of a person (release.py) and what the coordinator tells the door of Finance (after_recovery), with the real comparison, the real door (money_line, recovery_owner) and the real gate's rule. Stripe and Finance's books are made up (Life)."""
import contextlib
import json
import pathlib
import random
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import advice
import after_recovery
import money_hold
import money_line
import owner_wire
import recovery_books as r
import recovery_controller
import recovery_operator
import release
import schedule_state
import twice
from owner_wire import NoAnswer, Refused, canonical
from recovery_owner import install
from test_money_line import GOOD, TOKEN, Gate
from test_one_invoice_one_sum import DUE, OFTEN, ONE, Life

OTHER, NEW, LOST = ('fin-inv-' + x * 26 for x in 'BNL')
SET = 'cold-' + '0' * 32
LIVES = 60


class Shop:
    """A business after a recovery: its books and its Stripe (Life), the coordinator with its files, and Finance's owner with its door. lost: Finance has never heard of invoice LOST, and its page is paid."""

    def __init__(self, test, media=False, yes=True, steps=()):
        self.x = Life(media)
        self.croot, self.froot = (pathlib.Path(test.enterContext(tempfile.TemporaryDirectory())) for _ in range(2))
        (self.croot / 'recovery-selection.json').write_bytes(canonical({'selection': {'locator': {'set_id': SET}}, 'scope': {'account': 'acct_x', 'mode': 'TEST', 'accepted': 'none'}}))
        (self.croot / 'recovery-service-result.json').write_bytes(b'{}')
        self.people, self.during, self.silent, self.asked, self.skew = None, lambda: None, False, [], 0
        test.enterContext(patch.object(recovery_controller, 'judged', self.judged))
        test.enterContext(patch.object(recovery_controller, 'observation', self.observation))
        test.enterContext(patch('provider_recovery.transport_from_key', lambda *_: None))
        test.enterContext(patch.object(after_recovery, 'again', lambda ask, *s: ask()))
        test.enterContext(patch.object(release, 'again', lambda ask, *s: ask()))
        for step in steps:
            self.x.does(step)
        self.owns()
        self.begins()
        self.submit('money-hold', report_sha256='a' * 64, of=SET)
        self.owner.phase = 'OPEN'
        self.owner.front.opened = True
        recovery_controller.keep_report(self.croot, self.judged(None, None, None, 0, None, r.SHOW, 'day 1', (), None)[1])
        if yes:
            assert self.compares() == 'COMPARED', self.c.check
            after_recovery.yes(self.c, self.c.check['yes_to'])

    def owns(self):
        """Finance's owner starts anew."""
        gate = Gate()
        gate.opened = False
        self.owner = NS(member='finance', boot='b', phase='VERIFIED_CLOSED', front=gate, child=NS(poll=lambda: None), source=self.froot, root=self.froot, env={'FIN_SERVICE_TOKEN': TOKEN})
        self.owner.dispatch = lambda *a: {'held_invoices': self.owner.line.says(), 'new_money_held': money_hold.waits(self.froot)}
        install(self.owner)
        self.owner.line.now = lambda: time.time() + self.skew

    def restarts(self):
        self.owns()
        self.owner.phase, self.owner.front.opened = 'OPEN', True

    def begins(self):
        """Another coordinator on the same volume."""
        self.c = NS(root=self.croot, stripe_key='k', front=NS(opened=True), control_lock=threading.RLock(), doc={'boots': {'finance': 'b'}}, clients={'finance': NS(call=self.call)})

    def log(self):
        raw = b''.join(line + b'\n' for line in self.x.lines)
        path = self.froot / 'fin_log.jsonl'
        if not path.exists() or path.read_bytes() != raw:  # as Finance does it, no reader ever finds it half
            new = path.with_suffix('.%d' % threading.get_ident())
            new.write_bytes(raw)
            new.replace(path)
        return raw

    def call(self, path, body):
        if self.silent:
            raise NoAnswer('timeout')
        self.log()
        said = json.loads(canonical(self.owner.dispatch(path, body)))
        assert len(canonical(said)) < 32768
        return said

    def submit(self, action, **more):
        return self.call('/submit', {'member': 'finance', 'boot': 'b', 'action': action, **more})

    def observation(self, co, member, key, sample):
        if self.silent:
            raise NoAnswer('timeout')
        return self.log() if key == 'finance-log' else money_hold.asked(self.froot) if key == 'held-asked' else None

    def judged(self, co, port, scope, sample, clock, accepted, until, named, before):
        books = self.x.books()
        report = r.compare(books, self.x.stripe(), 'acct_x', False, self.x.at + 60, r.SHOW, named, True, before)
        self.during()
        return books, {'business': None, **report}

    def compares(self):
        after_recovery.compare_again(self.c)
        return self.c.check['state']

    def word(self, what, name, shown=None):
        release.works(self.c, [what, name, shown])
        assert len(canonical(self.c.release)) < 32768
        return self.c.release

    def says(self, what, name='line'):
        """He reads and confirms."""
        said = self.word(what, name)
        return self.word(what, name, said['sha256']) if said['state'] == 'SHOWN' else said

    def asks(self, path, method='POST', body=b'{}', auths=GOOD):
        self.log()
        said = self.owner.front.decides(method, '/fin/v1/' + path, body, auths)
        if callable(said):
            said(200, b'')
            return True
        return said[0] if type(said) is tuple else not said

    def page(self, name=ONE, **more):
        """Does whoever asks get a page?"""
        return self.asks(f'invoices/{name}/stripe-checkout', **more)

    def order(self, name=NEW, client='acme', **more):
        self.x.put('invoices', name, client_id=client, status='issued', total='1500.00', drafted_at='2026-10-03', **more)

    def lost(self, name='lost', page='complete', paid=True):
        """A page that was made after the backup for an invoice that the books do not have."""
        if paid:
            self.x.pay(name, DUE, 0, book=False)
        self.x.sessions['cs_' + name] = {'id': 'cs_' + name, 'client_reference_id': LOST, 'status': page, 'payment_intent': 'pi_' + name if paid else None, 'amount_total': DUE, 'created': self.x.at - 2 * r.READING, 'expires_at': self.x.at + 86400}

    def books_it(self, name='lost'):
        """Its line under missing is done."""
        self.x.book('F13u|pi_' + name, DUE, '2070')
        self.x.put('receipts', 'rct_' + name, status='unapplied', stripe={'payment_intent': 'pi_' + name})

    def status(self):
        return self.call('/status', {'member': 'finance', 'boot': 'discover'})

    def looks(self):
        after_recovery.at_the_look(self.c, self.status()['held_invoices'])

    def report(self):
        return after_recovery.report(self.croot)

    def mails(self):
        rows = after_recovery.about_names(self.c, {'finance': self.status()} if not self.silent else {})
        schedule_state.notices(rows)
        return {n['word'] for n in rows}


class Words(unittest.TestCase):
    def shop(self, *steps, **more):
        return Shop(self, steps=steps, **more)

    def test_one_invoice_from_before_one_word_one_page(self):
        s = self.shop()
        self.assertEqual((s.page(), s.mails()), (409, set()))
        said = s.word('page', ONE)
        self.assertEqual((said['state'], said['shown']['numbers']['due'], said['shown']['without_an_invoice'], s.page()), ('SHOWN', DUE, [], 409))
        self.assertEqual(said['next'], advice.THEN_WITH_DIGEST % ('page ' + ONE, said['sha256']))
        done = s.word('page', ONE, said['sha256'])
        self.assertEqual((done['state'], done['next']), ('DONE', advice.SEND_HIM_A_PAGE))
        self.assertTrue(s.word('page', ONE, said['sha256'])['already'].startswith(advice.IT_STANDS_UNTIL.partition('%')[0]))  # the same command again
        self.assertEqual((s.page(), s.page()), (True, 409))
        self.assertTrue(s.word('page', ONE, said['sha256'])['already'].startswith(advice.IT_WAS_USED.partition('%')[0]))
        again = s.word('page', ONE)
        self.assertEqual((again['state'], again['sha256'] != said['sha256'], again['shown']['last'].startswith('it was used')), ('SHOWN', True, True))
        self.assertEqual((s.word('page', ONE, again['sha256'])['state'], s.page()), ('DONE', True))

    def test_what_became_of_a_word(self):
        s = self.shop()
        sha = s.word('page', ONE)['sha256']
        s.word('page', ONE, sha)
        s.owner.front.decides('POST', f'/fin/v1/invoices/{ONE}/stripe-checkout', b'{}', GOOD)(409, b'{"detail":"Compliance"}')
        self.assertIn(advice.FINANCE_SAID % (409, '{"detail":"Compliance"}'), s.word('page', ONE, sha)['already'])
        s.says('page', ONE)
        s.owner.front.decides('POST', f'/fin/v1/invoices/{ONE}/stripe-checkout', b'{}', GOOD)  # killed before the answer
        self.assertIn(advice.NOBODY_KNOWS_THE_ANSWER, s.word('page', ONE)['shown']['last'])
        sha = s.word('page', ONE)['sha256']
        s.word('page', ONE, sha)
        s.page()
        self.assertNotIn('Finance', s.word('page', ONE, sha)['already'])  # it was made
        sha = s.says('page', ONE) and s.owner.line.record()['grants'][ONE]['shown']
        with patch.object(release.time, 'time', lambda: time.monotonic() * 0 + 4_000_000_000):
            self.assertIn(advice.IT_HAS_RUN_OUT.partition('%')[0], s.word('page', ONE, sha)['already'])
        self.assertEqual(release.HOUR, money_line.HOUR)

    def test_something_of_it_is_here(self):
        """Attacks 14 and 15: every reason at once, and the ways out. Neither page nor void."""
        for steps, why in ((('a part by bank',), advice.A_PART_IS_HERE % ('500.00 USD', '1500.00 USD')), (('debit',), advice.IT_IS_UNDER_WAY % 'a payment'), (('page', ('refund a part', 'p0')), 'are here already'), (('page', ('dispute', 'p0')), advice.IT_IS_UNDER_WAY % 'a dispute'),
                           (('page', 'Compliance refuses'), advice.COMPLIANCE_HOLDS_IT), (('a part by bank', 'debit'), advice.A_PART_IS_HERE % ('500.00 USD', '1500.00 USD')), (('a part by bank', 'debit'), advice.IT_IS_UNDER_WAY % 'a payment'), (('page', ('refund', 'p0'), ('refund fails', 'p0')), 'are here already')):
            with self.subTest(steps):
                s = self.shop(*steps)
                for what in ('page', 'void'):
                    said = s.word(what, ONE)
                    self.assertEqual(said['state'], 'REFUSED', said)
                    self.assertIn(why, said['why'])
                self.assertEqual((s.page(), s.asks(f'invoices/{ONE}/void')), (409, 409))
        s = self.shop('a part by bank')
        self.assertIn(advice.BOOK_THE_TRANSFER_BACK % s.x.rcts['rct_t50000']['entry_id'], s.word('page', ONE)['why'])
        s.x.invoice(status='void')
        self.assertIn(advice.IT_HAS_ENDED % 'void', s.word('void', ONE)['why'])

    def test_what_went_back_or_failed_is_not_here(self):
        for steps in (('page', ('refund', 'p0')), ('debit', ('bounces', 'p0'))):
            s = self.shop(*steps)
            self.assertEqual((s.says('page', ONE)['state'], s.page()), ('DONE', True), steps)

    def test_a_refund_that_finance_has_not_heard(self):
        """R45-REV-1, attack 15."""
        s = self.shop('page')
        s.x.heard, s.x.known = False, s.x.inv['status']
        s.x.does(('refund', 'p0'))
        self.assertIn('Finance shows it paid', s.word('page', ONE)['why'])
        self.assertEqual(s.page(), 409)

    def test_money_comes_at_any_moment(self):
        """Attack 13 (R45-NEM-1, R46-SPL-1): between the showing and the word, between its comparison and the door, and after it."""
        for when in ('shown', 'compared', 'given'):
            s = self.shop()
            sha, late = s.word('page', ONE)['sha256'], ['a part by bank']
            if when == 'shown':
                s.x.does(late.pop())
            s.during = lambda: late and when == 'compared' and s.x.does(late.pop())
            said = s.word('page', ONE, sha)
            self.assertEqual(said['state'], 'DONE' if when == 'given' else 'REFUSED', said)
            if when == 'given':
                s.x.does(late.pop())
            self.assertEqual(s.page(), 409, when)

    def test_new_business_goes_on_by_itself(self):
        """Attacks 9, 12 and 21 (R46-NEM-2): without a key, without Stripe, without a report, and long after."""
        s = self.shop()
        s.order()
        self.assertTrue(s.page(NEW))
        s.c.stripe_key = None
        for name in recovery_controller.REPORTS:
            (s.croot / name).write_bytes(b'{')
        s.looks()
        self.assertEqual((s.page(NEW), s.page()), (True, 409))
        self.assertIn(advice.GIVE_KEY[:40], s.word('page', ONE)['why'])
        s.c.stripe_key = 'k'
        s.x.hidden = {'txn_1'}
        s.x.pay('c8', book=False)
        s.x.hidden = set(s.x.txns)
        self.assertIn(advice.NOTHING_IS_LET_OUT % advice.SHORT, s.word('page', ONE)['why'])
        self.assertTrue(s.page(NEW))

    def test_a_lost_payment_shuts_for_all_until_his_word(self):
        """Attacks 16 and 18 (R44-SPL-1, R45-SPLIT-2)."""
        s = self.shop()
        s.order()
        s.lost()
        s.books_it()
        s.compares()
        self.assertEqual((s.page(NEW), s.page(), s.report()['shut'], s.mails() >= {'A_PAYMENT_HAS_NO_INVOICE'}), (409, 409, ['pi_lost'], True))
        self.assertIn(advice.NO_PAGE_FOR_ANYBODY, after_recovery.told(s.croot, 0, False)['next'])
        self.assertIn(advice.FIRST_SETTLED, s.word('page', ONE)['why'])
        self.assertIn(advice.IT_HAS_A_PAYMENT % 'pi_lost', s.word('settled', 'cs_lost')['why'])
        self.assertEqual(s.word('settled', 'pi_other')['why'], advice.NO_SUCH_PAYMENT)
        s.x.put('invoices', 'fin-inv-' + 'Q' * 26, client_id='acme', status='issued', total='70.00', drafted_at='2026-12-31')
        s.x.put('breaks', 'brk_u', leg='stripe_unknown_session', status='open')
        said = s.word('settled', 'pi_lost')
        self.assertEqual((said['shown']['before_a_void']['breaks'], said['shown']['open_invoices'].pop()['invoice']), (['brk_u'], 'fin-inv-' + 'Q' * 26))  # the newest, and of another sum
        self.assertEqual((said['state'], [p['name'] for p in said['shown']['payment']], {i['invoice'] for i in said['shown']['open_invoices']}), ('SHOWN', ['pi_lost'], {ONE, NEW}))
        s.order(OTHER)  # meanwhile
        self.assertEqual(s.word('settled', 'pi_lost', said['sha256'])['state'], 'DONE')
        s.order('fin-inv-' + 'P' * 26)
        self.assertEqual([s.page(n) for n in (ONE, NEW, OTHER, 'fin-inv-' + 'P' * 26)], [409, 409, 409, True])
        s.compares()  # it stands at Stripe as before
        self.assertEqual((s.page('fin-inv-' + 'P' * 26), s.report()['shut'], s.mails() & {'A_PAYMENT_HAS_NO_INVOICE', 'A_PAYMENT_IS_SETTLED_BY_A_PERSON'}), (True, [], {'A_PAYMENT_IS_SETTLED_BY_A_PERSON'}))
        self.assertIn('already done, on', s.word('settled', 'pi_lost')['already'])
        row, = json.loads(after_recovery.told(s.croot, 0)['text'])['pages']
        self.assertEqual((row['do'].endswith(advice.IS_SETTLED), advice.NO_PAGE_AT_ALL in row['do']), (True, False))
        self.assertEqual((s.says('settled-undo', 'pi_lost')['state'], s.page('fin-inv-' + 'P' * 26)), ('DONE', 409))
        self.assertEqual([p['settled'] for p in s.report()['pages']], [None])
        self.assertEqual((s.word('settled-undo', 'pi_lost')['already'], s.word('settled-undo', 'pi_x')['why']), ('already done', advice.NOTHING_TO_TAKE_BACK))

    def test_it_went_back_before_he_says_it(self):
        """Attack 18. A comparison opens nothing; and the word works although Stripe shows it no more."""
        s = self.shop()
        s.lost('open', page='open', paid=False)
        s.compares()
        self.assertEqual(s.report()['shut'], ['cs_open'])
        s.x.sessions['cs_open']['status'] = 'expired'
        s.compares()
        self.assertEqual((s.report()['pages'], s.report()['shut'], s.page()), ([], ['cs_open'], 409))
        self.assertIn('A_PAYMENT_HAS_NO_INVOICE', s.mails())
        self.assertIn(advice.NO_PAGE_FOR_ANYBODY, after_recovery.told(s.croot, 0)['next'])
        for name in recovery_controller.REPORTS:  # and if the report is gone, by the word of the door
            (s.croot / name).unlink()
        self.assertEqual(s.mails(), {'A_PAYMENT_HAS_NO_INVOICE'})
        s.compares()
        said = s.word('settled', 'cs_open')
        self.assertEqual((said['shown']['payment'], said['shown']['read']), ([{'name': 'cs_open', 'made': None}], advice.IT_IS_GONE))
        self.assertEqual((s.says('settled', 'cs_open')['state'], s.report()['shut']), ('DONE', []))

    def test_a_page_that_has_run_out_and_was_never_paid(self):
        """Attack 36, the one exception. Only if Stripe says it of exactly this page; whatever else it answers, the door stays shut. Neither the line nor what he has settled moves."""
        gone, intent = {'status': 'expired', 'payment_status': 'unpaid'}, {'id': 'pi_open', 'status': 'canceled', 'amount_received': 0}
        for name, page, payment, opens in (('run out', gone, None, True), ('its payment was cancelled', {**gone, 'payment_intent': 'pi_open'}, intent, True), ('it can still be paid', {'payment_status': 'unpaid'}, None, False), ('it was paid', {**gone, 'payment_status': 'paid'}, None, False),
                                           ('nobody says so', {'status': 'expired'}, None, False), ('it is done', {**gone, 'status': 'complete'}, None, False), ('another page', {**gone, 'id': 'cs_other'}, None, None), ('an empty answer', None, None, None), ('unknown', 404, None, False),
                                           ('a payment that can come', {**gone, 'payment_intent': 'pi_open'}, {**intent, 'status': 'processing'}, False), ('a payment that has come', {**gone, 'payment_intent': 'pi_open'}, {**intent, 'amount_received': 5}, False),
                                           ('a payment that says nothing', {**gone, 'payment_intent': 'pi_open'}, {'id': 'pi_open', 'status': 'canceled'}, False), ('a payment that Stripe does not know', {**gone, 'payment_intent': 'pi_open'}, 404, False)):
            with self.subTest(name):
                s = self.shop()
                s.order()
                s.lost('open', page='open', paid=False)
                s.compares()
                self.assertEqual((s.page(NEW), s.report()['shut'], s.report()['ended']), (409, ['cs_open'], []))
                line, real = s.owner.line.record()['line'], s.x.call
                listed = s.x.sessions['cs_open']
                s.x.sessions['cs_open'] = {**listed, 'status': 'expired'}

                def call(method, path, query=None):
                    for kind, said in (('checkout/sessions/cs_open', {**listed, **page} if type(page) is dict else page), ('payment_intents/pi_open', payment)):
                        if path == '/v1/' + kind:
                            return ('http', 404, None) if said == 404 else ('ok', 200, said or {})
                    return real(method, path, query)
                s.x.call = call
                self.assertEqual(s.compares(), 'REFUSED' if opens is None else 'COMPARED')
                self.assertEqual((s.page(NEW), s.owner.line.record()['shut'], s.owner.line.record()['line'], s.owner.line.record()['settled']), (True, [], line, {}) if opens else (409, ['cs_open'], line, {}))
                self.assertEqual(s.page(), 409)  # one of before, as ever

    def test_a_page_that_has_run_out_opens_for_itself_only(self):
        """Every payment stays, also one that was given back in full, and every other page. Late, twice and from an older coordinator it is as true; and it is no word for a payment or for another recovery."""
        s = self.shop()
        s.lost('open', page='open', paid=False)
        s.lost('other', page='open', paid=False)
        s.lost('back')
        s.compares()
        s.x.refund('back', DUE)
        asked, real = [], s.x.call
        s.x.call = lambda method, path, query=None: asked.append(path) or (('ok', 200, {**s.x.sessions['cs_open'], 'status': 'expired', 'payment_status': 'unpaid'}) if path.endswith('/cs_open') else real(method, path, query))
        s.compares()  # it runs out while the lists are read: one reading says both, and the next one decides
        self.assertEqual((s.report()['ended'], s.report()['shut'], [p for p in asked if '/sessions/pi_' in p]), ([], ['cs_open', 'cs_other', 'pi_back'], []))
        s.x.call = real
        s.x.sessions['cs_open'].update(status='expired', payment_status='unpaid')
        s.compares()
        self.assertEqual(s.report()['shut'], ['cs_other', 'pi_back'])
        turn = s.owner.line.record()['turn']
        self.assertEqual(s.submit('money-line', of=SET, ended=['cs_open'])['turn'], turn)
        for more in ({'ended': ['pi_back']}, {'ended': ['cs_other', 'pi_back']}, {'ended': 'cs_other'}, {'ended': [5]}, {'ended': ['cs_other'], 'of': 'another'}, {'ended': ['cs_other'], 'x': 1}):
            with self.assertRaisesRegex(Refused, 'money line context'):
                s.submit('money-line', **{'of': SET, **more})
        self.assertEqual(s.owner.line.record()['shut'], ['cs_other', 'pi_back'])
        s.x.sessions['cs_other'].update(status='expired', payment_status='unpaid')
        with patch.object(money_line.twice, 'save', side_effect=OSError(28, 'full')):
            s.compares()
        s.looks()  # it is sent again until it is heard
        self.assertEqual(s.status()['held_invoices']['shut'], ['pi_back'])

    def test_settled_for_an_open_page_and_then_it_is_paid(self):
        """Attack 34. And the word for the payment takes its page out as well."""
        for first in (True, False):
            s = self.shop()
            s.lost('open', page='open', paid=False)
            s.compares()
            if first:
                self.assertEqual(s.says('settled', 'cs_open')['state'], 'DONE')
            s.lost('open')
            s.books_it('open')
            s.compares()
            self.assertEqual(s.report()['shut'], ['pi_open'] if first else ['cs_open', 'pi_open'])
            self.assertEqual((s.says('settled', 'pi_open')['state'], s.report()['shut']), ('DONE', []))

    def test_the_same_work(self):
        """Attack 24: what stands without an invoice, settled too, and what is here for other invoices of this client, void ones too."""
        s = self.shop('page', ('refund', 'p0'))
        s.order(OTHER)
        s.x.put('invoices', NEW, client_id='acme', status='void', total='1500.00')
        s.x.put('receipts', 'rct_v', invoice_id=NEW, status='matched', amount='700.00')
        s.lost()
        s.books_it()
        s.compares()
        s.says('settled', 'pi_lost')
        said = s.word('page', OTHER)
        self.assertEqual([p['settled'] for p in said['shown']['without_an_invoice']], [True])
        self.assertEqual(([x['invoice'] for x in said['shown']['of_this_client']], said['shown']['read']), ([NEW], advice.IS_IT_THE_SAME_WORK))
        s.order('fin-inv-' + 'G' * 26, client='globex')
        self.assertEqual(s.word('page', 'fin-inv-' + 'G' * 26)['shown']['of_this_client'], [])

    def test_the_same_work_ordered_twice_is_voided_while_all_is_shut(self):
        s = self.shop()
        s.lost()
        s.books_it()
        s.compares()
        self.assertEqual((s.says('void', ONE)['next'], s.asks(f'invoices/{ONE}/void'), s.page()), (advice.NOW_VOID_IT, True, 409))

    def test_an_open_page_outlives_a_void(self):
        s = self.shop()
        s.x.put('stripe_sessions', 'cs_mine', invoice_id=ONE, status='open')
        s.x.sessions['cs_mine'] = {'id': 'cs_mine', 'client_reference_id': ONE, 'status': 'open', 'payment_intent': None, 'amount_total': DUE, 'created': s.x.at, 'expires_at': s.x.at + 86400}
        self.assertIn(advice.ITS_PAGE_IS_OPEN % 'cs_mine', s.word('void', ONE)['why'])
        self.assertEqual(s.says('page', ONE)['state'], 'DONE')  # Finance hands out the same one

    def test_two_lost_payments(self):
        """Attack 17 (R44-SPL-2)."""
        for first, second in (('a', 'b'), ('b', 'a')):
            s = self.shop()
            s.lost('a')
            s.books_it('a')
            s.compares()
            said = s.word('settled', 'pi_a')
            s.lost('b')
            s.books_it('b')
            self.assertEqual(s.word('settled', 'pi_a', said['sha256'])['state'], 'DONE') if first == 'a' else s.compares()
            self.assertEqual((s.page(), 'pi_b' in s.report()['shut']), (409, True))
            for n in (first, second):
                s.says('settled', 'pi_' + n)
            s.order()
            self.assertEqual((s.report()['shut'], s.page(NEW)), ([], True))

    def test_what_is_missing_comes_first(self):
        """R44: a line of his payment is not in the books."""
        s = self.shop('debit')
        s.x.heard, s.x.known = False, s.x.inv['status']
        s.x.does(('settles', 'p0'))
        self.assertIn(advice.ITS_LINE_FIRST, s.word('page', ONE)['why'])

    def test_before_the_yes(self):
        s = self.shop(yes=False)
        self.assertEqual([s.word(what, name)['why'] for what, name in (('page', ONE), ('void', ONE), ('line', 'line'))], [advice.FIRST_THE_YES] * 3)
        s.lost()
        s.books_it()
        s.compares()
        sha = s.c.check['yes_to']
        self.assertEqual((s.says('settled', 'pi_lost')['state'], s.c.check), ('DONE', None))
        s.compares()
        self.assertNotEqual(s.c.check['yes_to'], sha)
        self.assertEqual(after_recovery.yes(s.c, s.c.check['yes_to']), {'held': False})
        self.assertEqual((s.asks('invoices'), s.page()), (True, 409))

    def test_a_lost_payment_comes_between_the_check_and_the_yes(self):
        s = self.shop(yes=False)
        s.compares()
        name = s.c.check['yes_to']
        s.submit('money-line', of=SET, above=0, shut=['pi_x'], numbers=[])
        with self.assertRaisesRegex(Refused, 'holds another payment'):
            after_recovery.yes(s.c, name)
        self.assertTrue(s.status()['new_money_held'])

    def test_killed_between_the_line_and_the_end_of_the_hold(self):
        """Attack 2. The same yes ends it, whether the coordinator still knows that it has given it or not; and another yes does not."""
        for knows in (True, False):
            s = self.shop(yes=False)
            s.compares()
            name = s.c.check['yes_to']
            with patch.object(money_hold, 'end', side_effect=NoAnswer('killed')):
                with self.assertRaises(Refused):
                    after_recovery.yes(s.c, name)
            s.restarts()
            self.assertEqual((s.status()['new_money_held'], s.page(), s.asks('invoices')), (True, 409, False))
            if knows:
                self.assertEqual(after_recovery.yes(s.c, name), {'held': False})
            else:
                with self.assertRaisesRegex(Refused, 'changed'):
                    s.submit('money-yes', report_sha256='b' * 64, log_end=r.end_of(s.log()), turn=1)
                self.assertEqual(s.submit('money-yes', report_sha256=name, log_end=r.end_of(s.log()), turn=1), {'held': False})
            s.order()
            self.assertEqual((s.page(NEW), s.page()), (True, 409))

    def test_a_coordinator_that_was_killed_and_an_older_one(self):
        """Attacks 5 and 19 (R45-SPLIT-1, R44-SPL-2): no volume of it can open anything."""
        s = self.shop()
        older = {p.name: p.read_bytes() for p in s.croot.iterdir() if p.is_file()}
        s.lost()
        s.books_it()
        s.compares()
        newer = {p.name: p.read_bytes() for p in s.croot.iterdir() if p.is_file()}
        for files in (older, newer, older):
            for n, raw in files.items():
                (s.croot / n).write_bytes(raw)
            s.begins()
            s.looks()
            self.assertEqual((s.page(), s.status()['held_invoices']['shut']), (409, ['pi_lost']))
            s.order()
            self.assertEqual(s.page(NEW), 409)
        s.looks()
        self.assertEqual(s.report()['shut'], ['pi_lost'])  # the door knows more than that report, and it is in it now

    def test_the_record_goes_bad_or_an_older_volume_of_finance_is_put_back(self):
        """Attacks 6, 33, 35 and 42, from the look to the healed record. And it stays healed."""
        for bad in (b'{', None, 'older'):
            with self.subTest(bad):
                s = self.shop()
                s.order()
                older = {n: (s.froot / n).read_bytes() for n in money_line.NAMES}
                s.lost()
                s.books_it()
                s.compares()
                self.assertEqual(s.says('settled', 'pi_lost')['state'], 'DONE')
                for n in money_line.NAMES:
                    (s.froot / n).write_bytes(older[n] if bad == 'older' else bad) if bad else (s.froot / n).unlink()
                if bad is None:
                    (s.froot / money_hold.ENDED).unlink()  # the whole folder is another one
                s.looks()
                self.assertEqual((s.page(NEW), s.asks('invoices'), s.status()['held_invoices']['good']), (409, 503, False))
                self.assertIn('THE_RECORD_AT_THE_DOOR_IS_NOT_WHOLE', s.mails())
                self.assertIn(advice.THE_LINE_IS_BAD, after_recovery.told(s.croot, 0, False)['next'])
                self.assertEqual(s.word('settled', 'pi_lost')['state'], 'SHOWN')
                self.assertEqual(s.says('settled', 'pi_lost')['why'], advice.FIRST_THE_LINE)
                said = s.word('line', 'line')
                self.assertEqual(({i['invoice'] for i in said['shown']['open_invoices']}, [p['name'] for p in said['shown']['without_an_invoice']]), ({ONE, NEW}, ['pi_lost']))
                self.assertEqual(s.word('line', 'line', said['sha256'])['state'], 'DONE')
                self.assertEqual(s.says('settled', 'pi_lost')['state'], 'DONE')
                for n in range(6):
                    (s.restarts if n % 2 else s.begins)()
                    s.looks()
                    self.assertTrue(s.status()['held_invoices']['good'])
                s.order(OTHER)
                self.assertEqual((s.page(OTHER), s.page(NEW), s.word('line', 'line')['why']), (True, 409, advice.THE_LINE_IS_GOOD))

    def test_an_older_volume_right_after_a_word(self):
        """Checker 22 on 7c18c2fa: the coordinator counts along after each word."""
        s = self.shop()
        s.says('page', ONE)
        older = {n: (s.froot / n).read_bytes() for n in money_line.NAMES}
        s.page()
        s.looks()
        for n, raw in older.items():
            (s.froot / n).write_bytes(raw)
        s.looks()
        self.assertEqual((s.page(), s.status()['held_invoices']['good']), (409, False))
        s = self.shop()
        older = {n: (s.froot / n).read_bytes() for n in money_line.NAMES}
        with patch.object(after_recovery, 'door_hears'):
            s.says('page', ONE)
        for n, raw in older.items():
            (s.froot / n).write_bytes(raw)
        s.looks()
        self.assertFalse(s.status()['held_invoices']['good'])

    def test_the_disk_of_finance_is_full(self):
        """Checker 22 on 7c18c2fa: what was found is sent again at each look, and told after ten minutes."""
        s = self.shop()
        s.lost()
        s.books_it()
        with patch.object(money_line.twice, 'save', side_effect=OSError(28, 'full')):
            s.compares()
            for _ in range(3):
                s.looks()
            self.assertEqual((s.status()['held_invoices']['shut'], s.mails() & {'THE_DOOR_COULD_NOT_BE_TOLD'}), ([], set()))
            s.c.door_since -= after_recovery.SOON + 1
            s.looks()
            self.assertIn('THE_DOOR_COULD_NOT_BE_TOLD', s.mails())
            self.assertEqual(s.says('page', ONE)['state'], 'REFUSED')
        s.looks()
        self.assertEqual((s.status()['held_invoices']['shut'], s.mails() & {'THE_DOOR_COULD_NOT_BE_TOLD'}, s.page()), (['pi_lost'], set(), 409))

    def test_it_ends_while_he_is_shown_it(self):
        """Its money was read, and then somebody voided it past the door."""
        s = self.shop()
        s.during = lambda: s.x.invoice(status='void')
        self.assertEqual(s.word('page', ONE)['why'], advice.SOMETHING_CHANGED)

    def test_what_was_found_is_sent_until_it_is_heard_and_then_no_more(self):
        """Finance does not answer right after the comparison; and by the report alone nothing seems to have changed."""
        s = self.shop()
        sent, real = [], s.owner.dispatch
        s.owner.dispatch = lambda path, body: (sent.append(body.get('action')), real(path, body))[1]
        s.looks()
        self.assertEqual(sent, [None])  # the door knows it all
        s.lost()
        with patch.object(after_recovery, 'tell_door', side_effect=NoAnswer('timeout')):
            s.compares()
        self.assertEqual(s.report().get('shut'), [])
        s.looks()
        self.assertEqual((s.status()['held_invoices']['shut'], after_recovery.seen(s.croot)), (['pi_lost'], s.owner.line.record()['turn']))
        (s.croot / after_recovery.DOOR).write_bytes(canonical({'of': 'another', 'turn': 99}))
        self.assertEqual(after_recovery.seen(s.croot), 0)
        with self.assertRaisesRegex(Refused, 'was not taken'):
            recovery_controller.tell_line(lambda **_: {'of': 'another', 'turn': 1}, SET, 0, [], [])

    def test_another_command_while_one_works(self):
        s = self.shop()
        s.c.check_worker, s.c.release = NS(is_alive=lambda: True, join=lambda *_: None), None
        with self.assertRaisesRegex(Refused, 'a comparison is under way'):
            release.begins(s.c, 'page', ONE, None)
        s.c.release = {'state': 'RUNNING', 'asked': ['page', ONE, None]}
        self.assertIs(release.begins(s.c, 'page', ONE, None), s.c.release)  # the same one once more only hears how far it is
        with self.assertRaisesRegex(Refused, 'a comparison is under way'):
            release.begins(s.c, 'void', ONE, None)

    def test_the_look_waits_for_nobody(self):
        """It reports to the observer as well. And a record that is of another recovery is no word about this one: what is known here is sent, and its turn does not count."""
        s = self.shop()
        s.lost()
        s.silent = True
        with patch.object(after_recovery, 'again', owner_wire.again):
            begun = time.monotonic()
            after_recovery.at_the_look(s.c, None)
            self.assertLess(time.monotonic() - begun, 5)
        s.silent = False
        s.compares()
        s.looks()
        good, seen = s.status()['held_invoices'], after_recovery.seen(s.croot)
        with patch.object(after_recovery, 'door_hears') as heard:
            after_recovery.at_the_look(s.c, good)
            heard.assert_not_called()
            after_recovery.at_the_look(s.c, {**good, 'of': 'another', 'turn': seen + 50})
        self.assertEqual((heard.call_count, after_recovery.seen(s.croot)), (1, seen))

    def test_which_rows_are_in_which_mail(self):
        """What is here in a way that Finance does not show; what does not add up; what has no invoice; and not at all what is paid and only shown open, unless something of it waits or is missing (round 17, items 14 and 19)."""
        s = self.shop()
        name = {x: 'fin-inv-' + x * 26 for x in 'ABCDE'}
        row = lambda x, why, state, lost=False: {'invoice': name[x], 'why': why, 'state': state, 'page': 'cs_' + x, 'payment': None, 'client': 'acme', 'cents': 100, 'lost': lost, 'settled': None, 'do': ''}  # noqa: E731
        recovery_controller.keep_report(s.croot, {**s.report(), 'pages': [row('A', 'PAID_AND_SHOWN_OPEN', 'shown'), row('B', 'PAID_AND_SHOWN_OPEN', 'missing'), row('C', r.LOOK, r.LOOK), row('D', 'PAID_PAGE_UNKNOWN', 'missing'), row('E', 'PAID_INVOICE_UNKNOWN', None, True)]})
        rows = after_recovery.about_names(s.c, {'finance': s.status()})
        schedule_state.notices(rows)
        self.assertEqual({n['word']: n['what'] for n in rows}, {'INVOICES_ARE_HELD': '%s acme 1.00,%s acme 1.00' % (name['B'], name['D']), 'INVOICES_WHOSE_MONEY_DOES_NOT_ADD_UP': name['C'] + ' acme 1.00', 'A_PAYMENT_HAS_NO_INVOICE': name['E'] + ' acme 1.00'})

    def test_a_yes_names_the_numbers_and_what_shuts(self):
        s = self.shop('a part by bank')
        s.compares()
        value = s.report()
        row, = value['pages']
        self.assertEqual(len({r.yes_to(v) for v in (value, {**value, 'pages': [{**row, 'facts': {**row['facts'], 'bank': 1}}]}, {**value, 'shut': ['pi_x']})}), 3)

    def test_what_is_most_like_it_comes_first(self):
        """The same sum and the same client, then the newest."""
        s = self.shop()
        s.lost()
        s.books_it()
        s.x.put('invoices', LOST, client_id='acme', status='void', total='1500.00')  # so its client is known
        for x, client, total, day in (('B', 'other', '5.00', '01'), ('C', 'acme', '5.00', '02'), ('D', 'other', '1500.00', '03'), ('E', 'acme', '1500.00', '04'), ('F', 'other', '5.00', '09'), ('G', 'acme', '1500.00', '05')):
            s.x.put('invoices', 'fin-inv-' + x * 26, client_id=client, total=total, status='issued', drafted_at='2026-12-%sT00:00:00Z' % day)
        s.x.put('invoices', ONE, client_id='other', total='7.00', status='paid')
        s.compares()
        self.assertEqual(''.join(i['invoice'][8] for i in s.word('settled', 'pi_lost')['shown']['open_invoices']), 'GEDCFB')

    def test_what_has_no_invoice_comes_first_in_the_report(self):
        """It holds only so many rows, and what shuts the door is never the one that is left out."""
        s = self.shop('a part by bank')
        s.lost()
        with patch.object(r, 'LISTED', 1):
            s.compares()
        self.assertEqual(([p['lost'] for p in s.report()['pages']], s.report()['shut']), ([True], ['pi_lost']))

    def test_finance_dies_between_stripe_and_its_log(self):
        """Its page is made and can be paid, and Finance does not know it. Within the hour nobody has its address, and the word works. After that Stripe's list is asked: the word is refused, he is told why, and it ends with the page, a day later at most."""
        s = self.shop()
        s.says('page', ONE)
        self.assertIs(s.page(), True)
        s.x.sessions['cs_dead'] = {'id': 'cs_dead', 'client_reference_id': ONE, 'status': 'open', 'payment_intent': None, 'amount_total': DUE, 'created': s.x.at, 'expires_at': s.x.at + 86400}
        self.assertEqual((s.says('page', ONE)['state'], s.page()), ('DONE', True))
        s.x.sessions['cs_dead']['created'] -= 2 * r.READING
        for what in ('page', 'void'):
            self.assertIn(advice.IT_IS_UNDER_WAY % 'a page', s.word(what, ONE)['why'])
        self.assertEqual((s.page(), s.report()['shut'], [p['why'] for p in s.report()['pages']]), (409, [], ['OPEN_PAGE_UNKNOWN']))  # nobody else waits for it
        s.x.sessions['cs_dead']['status'] = 'expired'
        self.assertEqual((s.says('page', ONE)['state'], s.page()), ('DONE', True))

    def test_an_order_that_is_none(self):
        """While Finance is shut for a backup no word is taken; nor one that this program does not know."""
        s = self.shop()
        word = {'of': SET, 'do': 'void', 'names': [ONE], 'turn': s.owner.line.record()['turn'], 'shown': None, 'read_to': None, 'invoice': None}
        for phase, more in (('CLOSED', {}), ('OPEN', {'do': 'release'}), ('OPEN', {'names': []}), ('OPEN', {'turn': '1'}), ('OPEN', {'x': 1})):
            s.owner.phase = phase
            with self.assertRaisesRegex(Refused, 'money line context'):
                s.submit('money-line', **{**word, **more})

    def test_there_is_no_record_although_there_was_a_recovery(self):
        s = self.shop()
        for name in (*money_line.NAMES, money_hold.ENDED):
            (s.froot / name).unlink()
        self.assertIsNone(s.status()['held_invoices'])
        self.assertEqual(s.mails(), {'THE_RECORD_AT_THE_DOOR_IS_NOT_WHOLE'})
        s.looks()
        said = after_recovery.told(s.croot, 0)['next']
        self.assertEqual((advice.THE_LINE_IS_BAD in said, 'nothing is to be done' in said, s.page(OTHER)), (True, False, 409))

    def test_finance_is_silent(self):
        """Attack 26 (R46-NEM-4)."""
        s = self.shop()
        said = s.word('page', ONE)
        real = s.owner.dispatch

        def lost(path, body):
            out = real(path, body)
            if body.get('do') == 'page':
                raise NoAnswer('its answer was lost')
            return out
        s.owner.dispatch = lost
        self.assertEqual(s.word('page', ONE, said['sha256'])['why'], advice.FINANCE_IS_SILENT)
        s.silent = True
        for what, name in (('page', ONE), ('void', ONE), ('settled', 'pi_x'), ('settled-undo', 'pi_x'), ('line', 'line')):
            self.assertEqual(s.word(what, name)['why'], advice.FINANCE_IS_SILENT)
        s.silent, s.owner.dispatch = False, real
        self.assertIn('it stands until', s.word('page', ONE, said['sha256'])['already'])

    def test_a_request_hangs(self):
        """Attack 1: the command waits for it, and then it is done. One that never ends does nothing."""
        s = self.shop()
        s.lost()
        s.books_it()
        s.compares()
        s.owner.front.passed, s.owner.front.hangs = 3, {3}
        slept = []

        def sleep(n):
            slept.append(n)
            if len(slept) == 4:
                s.order(OTHER)
                s.owner.front.hangs.clear()
        sha = s.word('settled', 'pi_lost')['sha256']
        with patch.object(release.time, 'sleep', sleep):
            self.assertEqual((s.word('settled', 'pi_lost', sha)['state'], len(slept), s.page(OTHER)), ('DONE', 4, 409))
        s.says('settled-undo', 'pi_lost')
        s.owner.front.hangs, clock = {3}, [0.0]
        sha = s.word('settled', 'pi_lost')['sha256']
        with patch.object(release, 'time', NS(monotonic=lambda: clock[0], sleep=lambda n: clock.__setitem__(0, clock[0] + 50), time=time.time)):
            self.assertEqual(s.word('settled', 'pi_lost', sha)['why'], advice.SOMEBODY_HANGS)
        self.assertEqual(s.status()['held_invoices']['shut'], ['pi_lost'])

    def test_who_asked_is_told(self):
        s = self.shop()
        s.page()
        s.compares()
        self.assertEqual(([a['invoice'] for a in s.report()['asked']], s.mails()), ([ONE], {'CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM'}))
        s.says('page', ONE)
        s.page()
        s.compares()
        self.assertEqual((s.report()['asked'], s.mails()), ([], set()))
        self.assertTrue(s.word('page', ONE, 'f' * 64)['next'].startswith(advice.IT_HAS_CHANGED))  # with the digest of another day
        s.page()
        s.x.invoice(status='paid')
        s.compares()
        self.assertEqual(s.report()['asked'], [])

    def test_an_answer_fits_into_the_wire(self):
        """Attack 26 (R46-NEM-5, CF-6): by its bytes, and it says how the rest is shown."""
        s = self.shop()
        for n in range(150):
            s.order('fin-inv-%026d' % n, client='c' * 120)
        s.lost()
        s.books_it()
        s.compares()
        seen, start = set(), None
        said = s.word('settled', 'pi_lost')
        while True:
            seen |= {i['invoice'] for i in said['shown']['open_invoices']}
            if 'the_rest' not in said['shown']:
                break
            words = said['shown']['the_rest'].split('recovery ')[1].split()
            self.assertNotEqual(words[2], start)
            start = words[2]
            said = s.word(*words)
        self.assertEqual(len(seen), 151)
        wide = release.some({'open_invoices': [{'x': 'y' * 9000}] * 9}, 'line', 'line', 1)
        self.assertEqual((len(wide['open_invoices']), wide['the_rest']), (2, advice.THE_REST % ('line', 3)))
        self.assertEqual(release.some({'open_invoices': [1] * 90}, 'line', 'line', 1)['the_rest'], advice.THE_REST % ('line', 41))  # as the runbook says

    def test_the_command(self):
        """As it is typed, through the operator and the coordinator."""
        s = self.shop()
        s.c.release = None
        me = NS(call=lambda p, b: json.loads(canonical(after_recovery.control(s.c, p, b))))
        ask = lambda *words: recovery_operator.ask(me, list(words), sleep=lambda n: time.sleep(.001))
        said = ask('page', ONE)
        self.assertEqual(said['state'], 'SHOWN')
        self.assertEqual(ask('page', ONE, said['sha256'])['state'], 'DONE')
        with self.assertRaisesRegex(Refused, 'nothing to heal'):
            ask('line')
        with contextlib.suppress(Refused):
            ask('line', 'from-3')
        self.assertEqual(s.c.release['asked'], ['line', 'line', 'from-3'])

    def test_many_numbers_of_lost_invoices(self):
        """Each order carries as many as the wire takes."""
        s = self.shop()
        for n in range(350):
            s.x.sessions['cs_%d' % n] = {'id': 'cs_%d' % n, 'client_reference_id': 'fin-inv-%026d' % n, 'status': 'expired', 'payment_intent': None, 'amount_total': 1, 'created': s.x.at - 2 * r.READING, 'expires_at': s.x.at}
        s.compares()
        self.assertEqual((len(s.owner.line.record()['numbers']), s.report()['shut']), (350, []))


class Killed(BaseException):
    """The coordinator dies. Nothing in it can catch that."""


class Business(Shop):
    """A random life after a recovery, and the account that the oracle keeps of it: which invoices are of before, which names shut the door, which words stand. It never looks into the record at the door."""

    def __init__(self, test, dice):
        self.dice, self.names, self.old, self.shut, self.settled, self.standing, self.stray = dice, [ONE, OTHER], {ONE, OTHER}, set(), set(), {}, {}
        self.since, self.at_reading, self.hours, self.whole, self.kept, self.part, self.parts, self.cut = [], {}, 0, True, None, None, 0, None
        super().__init__(test, media=dice.random() < .2, yes=False)
        self.x.put('invoices', OTHER, client_id='other', status='issued', total='900.00', drafted_at='2026-10-01')
        for _ in range(dice.randint(0, 5)):
            self.happens()
        for _ in range(dice.choice((0, 0, 1, 2))):
            self.a_lost_one()
        self.during = self.read
        assert self.compares() == 'COMPARED', self.c.check
        self.c.check.update(missing=0, disagree='none')  # he has done what stands at the lines: that is test_recovery_books
        after_recovery.yes(self.c, self.c.check['yes_to'])
        self.works = True
        self.during = lambda: (self.read(), self.dice.random() < .15 and self.happens())

    # ---- what happens
    def happens(self):
        """Something of the money of ONE."""
        can = [c for c in self.x.possible() if not (self.works and (c == 'an unknown page' or c in ('page', 'debit') and not self.x.heard))]  # from the yes on only Finance makes pages, and it knows them
        if can:
            others = {n: self.x.sessions.pop(n) for n in ['cs_' + n for n in self.stray]}  # Life knows only its own pages
            self.x.does(self.dice.choices(can, [OFTEN.get(c if type(c) is str else c[0], 1) for c in can])[0])
            self.x.sessions.update(others)
            self.noted((ONE, *self.x.said[-1]))

    def noted(self, what):
        for since in (self.since, *(s['since'] for s in self.standing.values())):
            since.append(what)

    def money_of_the_other(self):
        """A part of the other invoice comes by bank, and is given back and booked back."""
        if self.part is None and self.parts < 9:
            self.parts += 1
            n = 'rct_o%d' % self.parts
            self.x.book('F1u|' + n, 30000, '2070', mine='1010')
            self.part = n, 'je-%d' % self.x.n
            self.x.put('receipts', n, receipt_id=n, amount='300.00', invoice_id=None, status='unapplied', entry_id=self.part[1], reference_token=OTHER)
        elif self.part:
            self.x.book('corr|' + self.part[0], -30000, '2070', memo='F1u', reverses=self.part[1], mine='1010')
            self.part = None
        self.noted((OTHER, 'a part', None, 'heard'))

    def deaf(self):
        if self.x.heard:
            self.x.heard, self.x.known = False, self.x.inv['status']

    def a_lost_one(self):
        if len(self.stray) < 4:
            name = 'lost%d' % len(self.stray)
            self.stray[name] = how = self.dice.choice(('complete', 'complete', 'open'))
            self.lost(name, how, how == 'complete')

    def a_page_ends(self):
        for name in [n for n, how in self.stray.items() if how == 'open'][:1]:
            self.stray[name] = how = self.dice.choice(('complete', 'expired'))
            self.x.sessions['cs_' + name].update(status=how, payment_status='paid' if how == 'complete' else 'unpaid')
            if how == 'complete':
                self.x.pay(name, DUE, 0, book=False)
                self.x.sessions['cs_' + name]['payment_intent'] = 'pi_' + name

    def orders(self):
        if len(self.names) < 8:
            self.names.append('fin-inv-' + 'CDEFGH'[len(self.names) - 2] * 26)
            self.order(self.names[-1])
            self.old |= set() if self.whole else {self.names[-1]}

    def read(self):
        """Stripe and the books have been read for a comparison."""
        self.shut -= {'cs_' + n for n, how in self.stray.items() if how == 'expired'}  # the one fact that opens
        self.shut |= {('pi_' if how == 'complete' else 'cs_') + n for n, how in self.stray.items() if how != 'expired'} - self.settled
        self.since, self.at_reading = [], {ONE: [self.x.sum(), self.x.undecided(), self.x.blocked, self.x.finance()], OTHER: [30000 if self.part else 0, False, False, 'issued']}

    def an_hour(self):
        self.skew += 3600
        self.hours += 1

    # ---- what he says
    def call(self, path, body):
        """Sometimes the coordinator dies right before or right after the door has taken a word. Whether it has taken it the door's answer says, which then nobody hears."""
        word = body.get('do') not in (None, 'look')
        if word and self.cut == 'before':
            raise Killed
        said = super().call(path, body)
        if word and said.get('done'):
            self.taken = True
            if self.cut == 'after':
                raise Killed
        return said

    def he_says(self, what, name='line'):
        """-> is it taken? Cut off, another coordinator stands on the same volume."""
        self.taken, self.cut = False, self.dice.choices((None, 'before', 'after'), (8, 1, 1))[0]
        try:
            said = self.says(what, name)
            assert (said['state'] == 'DONE' and not said.get('already')) == self.taken, said
        except Killed:
            self.begins()
        self.cut = None
        return self.taken

    def a_word(self):
        what, name = self.dice.choice(('page', 'page', 'void')), self.dice.choice(self.names)
        if self.he_says(what, name):
            self.standing[name] = {'what': what, 'hour': self.hours, 'then': self.at_reading.get(name), 'since': list(self.since)}

    def settles(self):
        name = self.dice.choice(sorted(self.shut)) if self.shut else None
        if name and self.he_says('settled', name):
            both = {name, 'cs_' + name[3:]} & self.shut
            self.shut, self.settled, self.old = self.shut - both, self.settled | both, self.old | set(self.names)

    def takes_back(self):
        name = self.dice.choice(sorted(self.settled)) if self.settled else None
        if name and self.he_says('settled-undo', name):
            self.shut, self.settled = (self.shut | {name}) - set(self.report().get('ended', ())), self.settled - {name}

    def heals(self):
        if not self.whole and self.he_says('line'):
            self.whole, self.old, self.standing = True, set(self.names), {}

    # ---- what breaks
    def volumes(self):
        return {p.name: p.read_bytes() for p in self.croot.iterdir()}, {n: (self.froot / n).read_bytes() for n in money_line.NAMES}

    def keeps(self):
        self.kept = self.volumes()

    def an_older_coordinator(self):
        if self.kept:
            for p in self.croot.iterdir():
                p.unlink()
            for n, raw in self.kept[0].items():
                (self.croot / n).write_bytes(raw)
            self.begins()
            self.looks()  # what its report names shuts once more, also a page that has ended since: that only shuts
            self.shut |= set(r.found(self.report())['shut']) - self.settled

    def a_bad_copy(self):
        good = self.owner.line.record()
        if len(twice.good(self.owner.line.copies())) == 2:  # the next comparison makes it good again
            (self.froot / self.dice.choice(money_line.NAMES)).write_bytes(b'{')
            assert self.owner.line.record() == good

    def another_record(self):
        """Both copies are bad, or they are those of an older volume. The next look sees it, seconds later."""
        files = self.dice.choice((dict.fromkeys(money_line.NAMES, b'{'), self.kept and self.kept[1]))
        if files:
            for n, raw in files.items():
                (self.froot / n).write_bytes(raw)
            if self.owner.line.record()['turn'] < after_recovery.seen(self.croot):
                self.whole, self.settled, self.standing, self.old = False, set(), {}, set(self.names)
                self.looks()
                self.shut = set(self.owner.line.record()['shut'])  # what both of them still know
            else:  # the coordinator is of before as well: then nobody knows of what came after that day (runbook)
                self.lost_days = True

    lost_days = works = False

    # ---- who asks
    def somebody_asks(self):
        """For a page, a void, a rejection or a cancel. -> what is wrong, or None."""
        name, kind = self.dice.choice(self.names), self.dice.choice(('page', 'page', 'GET', 'void', 'reject', 'cancel'))
        kind = 'void' if kind == 'cancel' and not (name == ONE and self.x.media) else kind
        path, method, body = {'page': ('invoices/%s/stripe-checkout', 'POST', b'{}'), 'GET': ('invoices/%s/stripe-checkout', 'GET', b''), 'void': ('invoices/%s/void', 'POST', b'{}'), 'reject': ('invoices/%s/decision', 'POST', b'{"decision":"reject"}'), 'cancel': ('media-buys/fin-buy-1/cancel%.0s', 'POST', b'{}')}[kind]
        got, word, is_page = self.asks(path % name, method, body) is True, self.standing.get(name), kind in ('page', 'GET')
        if name not in self.old:
            return None if got == (not self.shut or not is_page) else 'a new one, and %s %s: %s' % (kind, 'goes' if got else 'does not', sorted(self.shut))
        fits = word and word['what'] == ('page' if is_page else 'void') and word['hour'] == self.hours and not (is_page and self.shut) and kind != 'GET'
        mine = word and [x for x in word['since'] if x[0] == name and x[3] == 'heard' and not x[1].startswith(('debit', 'bounces', 'Andre'))]  # of a debit that has just begun or has failed Life writes nothing, and to close a break is no money
        if got:
            self.standing.pop(name, None)
            if not fits:
                return '%s for one of before, and no word: %s, %s' % (kind, word, sorted(self.shut))
            if name in (ONE, OTHER) and (mine or word['then'] != [0, False, False, 'issued']):
                return '%s of %s, and something of it was here: %s' % (kind, name[8], word)
        elif fits and not [x for x in word['since'] if x[3] == 'heard']:
            return 'his word stood, and %s does not go' % kind

    def ends(self):
        """Nothing is shut for good: whatever happened, he gets to the page of an invoice of which nothing is here, and the next order gets one by itself."""
        self.during = self.read
        if self.part:
            self.money_of_the_other()
        self.compares()
        for _ in range(30):
            self.heals()
            self.compares()
            self.settles()
        name = 'fin-inv-' + 'Z' * 26
        self.order(name)
        if self.shut or not self.page(name):
            return 'a new one gets no page any more: %s' % sorted(self.shut)
        for name in (OTHER, *[ONE] * (self.x.wants() == 'free')):
            if self.says('page', name)['state'] != 'DONE' or self.page(name) is not True:
                return 'no way to the page of %s: %s' % (name[8], self.c.release)


class RandomLives(unittest.TestCase):
    OFTEN = {'happens': 8, 'deaf': .3, 'a_lost_one': 1, 'a_page_ends': 2, 'orders': 4, 'compares': 3, 'looks': 3, 'a_word': 14, 'settles': 7, 'takes_back': 1, 'somebody_asks': 24, 'money_of_the_other': 1.5, 'an_hour': 2, 'begins': 1, 'restarts': 1, 'keeps': 1, 'an_older_coordinator': 1, 'a_bad_copy': 1, 'another_record': .6, 'heals': 3}

    def life(self, seed, length=40):
        """-> (what is wrong or None, what was done)"""
        dice, did = random.Random(seed), []
        with contextlib.ExitStack() as stack:
            b = Business(NS(enterContext=stack.enter_context), dice)
            for _ in range(length):
                did.append(dice.choices(list(self.OFTEN), list(self.OFTEN.values()))[0])
                wrong = getattr(b, did[-1])()
                if b.lost_days:
                    return None, did
                if did[-1] == 'somebody_asks' and wrong:
                    return wrong, did
            return b.ends(), [*did, 'ends']

    def test_random_lives(self):
        """Red test 29. Several invoices and several words in any order, with what happens to the money, lost payments that are found late, older volumes and broken copies between them: no page for one of before without a word of this hour over a sum of which nothing is here; no page for
        anybody while a payment without an invoice stands; and nothing stays shut for good."""
        wrong = {}
        for seed in range(LIVES):
            said, did = self.life(seed)
            if said:
                wrong.setdefault(said[:60], (seed, said, did))
        self.assertEqual(wrong, {})


if __name__ == '__main__':
    unittest.main()
