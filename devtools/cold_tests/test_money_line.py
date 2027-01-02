"""The line (round 20): what Finance's door lets through after a recovery, and what each order of the coordinator does to its record. Attack by attack, as in the table of the page of design. Finance's log is made up, in its own form."""
import itertools
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import _runtime_path  # noqa: F401
import advice
import capacity_policy
import money_hold
import money_line
import recovery_books as r
import recovery_owner
import twice
from owner_wire import Refused, canonical
from test_recovery_books import Company

TOKEN = 'finance-service-token'
GOOD = ['Bearer ' + TOKEN]
OLD, TWO, NEW = ('fin-inv-' + x * 26 for x in 'ATN')
SHA = 'a' * 64


class Gate:
    """cold_front, as far as this program asks it."""

    def __init__(self):
        self.passed, self.hangs = 0, set()

    def since(self, mark):
        return not any(n <= mark for n in self.hangs)


class Business(unittest.TestCase):
    """OLD and TWO were made before the disaster."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.x, self.front, self.at = Company(), Gate(), 1_800_000_000
        self.invoice(OLD)
        self.invoice(TWO, 'globex', buy='fin-buy-2', status='draft')
        self.door = self.again()

    def again(self):
        """The owner starts anew: only what is on the volume is left."""
        self.door = money_line.Line(self.root, self.root / 'fin_log.jsonl', lambda: TOKEN, self.front, lambda: self.at)
        return self.door

    def log(self):
        (self.root / 'fin_log.jsonl').write_bytes(b''.join(x + b'\n' for x in self.x.lines))

    def put(self, coll, name, **rec):
        self.x.put(coll, name, **rec)
        self.log()

    def invoice(self, name, client='acme', buy=None, status='issued', **more):
        self.put('invoices', name, client_id=client, status=status, total='1200.00', **({'media_buy_id': buy} if buy else {}), **more)

    def end(self):
        return r.end_of(self.door.books())

    def turn(self):
        return self.door.record()['turn']

    def hold(self, of='set-1'):
        self.door.begins(of)
        money_hold.begin(self.root, SHA)

    def yes(self):
        self.door.yes(self.turn(), SHA)
        money_hold.end(self.root, SHA)

    def finds(self, *shut, above=0, numbers=(), of='set-1'):
        return self.door.finds({'of': of, 'above': above, 'shut': list(shut), 'numbers': list(numbers)})

    def recovered(self):
        self.hold()
        self.yes()
        self.invoice(NEW)

    def body(self, do, *names, turn=None, **more):
        """The order as the coordinator makes it from one reading."""
        grant = {'read_to': self.end(), 'invoice': r.digest(money_line.invoice_of(self.door.books(), names[0])), 'shown': f'{do}-{self.turn()}'} if do in ('page', 'void') else {}
        return {'do': do, 'of': 'set-1', 'names': list(names), 'turn': self.turn() if turn is None else turn, **grant, **more}

    def word(self, do, *names, **more):
        return self.door.word(self.body(do, *names, **more))

    def asks(self, path, method='POST', body=b'{}', auths=GOOD):
        """-> True: it goes on to Finance (which says 200); or the status of the door."""
        said = self.door.decides(method, '/fin/v1/' + path, body, auths)
        if callable(said):
            self.assertEqual(said(200, b'page'), b'page')
            return True
        return said[0] if said else True

    def page(self, name=OLD, **more):
        return self.asks(f'invoices/{name}/stripe-checkout', **more)

    def refuses(self, why, act, *args, **more):
        with self.assertRaises(Refused) as caught:
            act(*args, **more)
        self.assertEqual(str(caught.exception), why)


ENDS = {'void': f'invoices/{OLD}/void', 'decision': f'invoices/{TWO}/decision', 'cancel': 'media-buys/fin-buy-2/cancel'}


class Words(Business):
    def test_a_business_that_never_had_a_disaster(self):
        """No record and no sign of a recovery: this door does not exist."""
        for path in (*ENDS.values(), f'invoices/{OLD}/stripe-checkout', 'invoices', 'media-buys'):
            self.assertIs(self.door.decides('POST', '/fin/v1/' + path, b'{}', []), False)
        self.assertIsNone(self.door.says())

    def test_old_and_new(self):
        """Attacks 8, 9 and 10."""
        self.recovered()
        self.invoice(TWO, 'globex', buy='fin-buy-2')  # the draft of before is approved after the line
        self.assertEqual([self.page(n, method=m) for n in (OLD, TWO) for m in ('GET', 'POST')], [409] * 4)
        self.assertEqual([self.page(NEW, method=m) for m in ('GET', 'POST')], [True] * 2)
        self.assertEqual([self.asks(p) for p in ENDS.values()], [409] * 3)
        self.assertEqual([self.asks(f'invoices/{NEW}/{w}') for w in ('void', 'decision')] + [self.asks('media-buys/fin-buy-9/cancel')], [True] * 3)
        self.assertEqual(set(money_hold.asked(self.root)), {OLD, TWO})

    def test_however_the_way_is_written(self):
        """Attack 39. And an approval is one only if every reader takes it for one."""
        self.recovered()
        self.assertEqual([self.asks(p) for p in (f'invoices/{OLD}/stripe%2Dcheckout', f'invoices/{OLD}/stripe-checkout/', f'invoices/{OLD}/stripe-checkout?x=1', f'invoices/fin%2Dinv-{"A" * 26}/stripe-checkout', f'invoices/{OLD}/%76oid/')], [409] * 5)
        for body, goes in ((b'{"decision":"approve"}', True), (b'{"decision":"reject"}', 409), (b'{"decision":"reject","decision":"approve"}', 409), (b'{"decision":"approve","decision":"reject"}', 409), (b'{"decision":"approve","x":{"decision":"reject"}}', 409), (b'{', 409), (b'{}', 409), (b'[]', 409)):
            self.assertEqual(self.asks(ENDS['decision'], body=body), goes, body)
        self.assertEqual(self.asks(ENDS['void'], body=b'{"decision":"approve"}'), 409)

    def test_one_page_for_one_word(self):
        """Attacks 3 and 4, 30."""
        self.recovered()
        for _ in range(2):  # used; and the word again
            self.assertEqual(self.word('page', OLD)['done'], 'page')
            self.assertEqual((self.page(TWO), self.page(method='GET'), self.asks(ENDS['void'])), (409, 409, 409))
            self.assertEqual([self.page(), self.page()], [True, 409])
            g = self.door.record()['grants'][OLD]
            self.assertEqual((g['used'], g['answer']), (self.at, [200, '']))
            self.at += 60
        self.assertEqual(json.loads(self.door.decides('POST', f'/fin/v1/invoices/{OLD}/stripe-checkout', b'{}', GOOD)[1]), json.loads(advice.NO_PAGE_YET))

    def test_many_at_once_for_one_word(self):
        self.recovered()
        self.word('page', OLD)
        said, start = [], threading.Barrier(6)
        threads = [threading.Thread(target=lambda: (start.wait(), said.append(self.page()))) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(said, key=str), sorted([True] + [409] * 5, key=str))

    def test_what_finance_said_to_it(self):
        self.recovered()
        self.word('page', OLD)
        self.door.decides('POST', f'/fin/v1/invoices/{OLD}/stripe-checkout', b'{}', GOOD)(409, b'{"detail":"no"}')
        self.assertEqual(self.door.record()['grants'][OLD]['answer'], [409, '{"detail":"no"}'])
        self.word('page', OLD)
        slow, turn = self.door.decides('POST', f'/fin/v1/invoices/{OLD}/stripe-checkout', b'{}', GOOD), self.turn()
        slow(409, b'x')
        self.assertEqual(self.turn(), turn)  # no word fails for it
        self.at += 9
        self.word('page', OLD)
        self.door.decides('POST', f'/fin/v1/invoices/{OLD}/stripe-checkout', b'{}', GOOD)
        slow(409, b'late')  # the answer to the use before this one
        self.assertIsNone(self.door.record()['grants'][OLD]['answer'])

    def test_who_is_told_and_who_has_his_page(self):
        self.recovered()
        self.page()
        self.assertEqual(set(money_hold.asked(self.root)), {OLD})
        self.word('page', OLD)
        self.door.decides('POST', f'/fin/v1/invoices/{OLD}/stripe-checkout', b'{}', GOOD)(409, b'no')
        self.assertEqual(set(money_hold.asked(self.root)), {OLD})  # he has none yet
        self.word('page', OLD)
        self.page()
        self.assertEqual(money_hold.asked(self.root), {})

    def test_what_ends_a_grant(self):
        """Attack 13."""
        def nothing():
            pass
        cases = {
            'nothing': (nothing, True), 'an hour less a second': (lambda: setattr(self, 'at', self.at + 3599), True), 'an hour': (lambda: setattr(self, 'at', self.at + 3600), 409), 'the clock went back': (lambda: setattr(self, 'at', self.at - 1), 409),
            'money for it': (lambda: self.put('receipts', 'rct_1', invoice_id=None, reference_token=OLD, status='unapplied'), 409), 'money of nobody': (lambda: self.put('receipts', 'rct_2', invoice_id=None, reference_token=None, status='unapplied'), 409),
            'money for another': (lambda: self.put('receipts', 'rct_3', invoice_id=TWO, status='matched'), True), 'an entry by hand': (lambda: (self.x.book('corr|x', 5), self.log()), 409),
            'its page is done': (lambda: self.put('stripe_sessions', 'cs_1', invoice_id=OLD, status='complete'), 409), 'the invoice is another one': (lambda: self.invoice(OLD, status='paid'), 409),
            'a lost payment is found': (lambda: self.finds('pi_lost'), 409), 'the log is another one': (lambda: (self.x.lines.pop(), self.log()), 409),
        }
        for name, (happens, goes) in cases.items():
            with self.subTest(name):
                self.doCleanups()
                self.setUp()
                self.recovered()
                self.word('page', OLD)
                happens()
                self.assertEqual(self.page(), goes)

    def test_a_word_on_an_older_reading(self):
        """Between the reading that he was shown and the word something was written."""
        for kind in ('page', 'void'):
            self.doCleanups()
            self.setUp()
            self.recovered()
            body = self.body(kind, OLD)
            self.put('receipts', 'rct_1', invoice_id=OLD, status='matched')
            self.refuses(advice.SOMETHING_CHANGED, self.door.word, body)
            self.refuses(advice.SOMETHING_CHANGED, self.word, kind, OLD, invoice='0' * 64)

    def test_a_void_has_a_word_of_its_own(self):
        """Each of the three ways, once; and never a page by it."""
        for name, path in ((OLD, ENDS['void']), (TWO, ENDS['decision']), (TWO, ENDS['cancel'])):
            self.doCleanups()
            self.setUp()
            self.recovered()
            self.word('void', name)
            self.assertEqual((self.page(name), [self.asks(p) for p in ENDS.values() if p != path and not (name == TWO and p != ENDS['void'])]), (409, [409] * (2 if name == OLD else 1)))
            self.assertEqual([self.asks(path), self.asks(path)], [True, 409])
        self.assertIn('recovery void', json.loads(self.door.decides('POST', '/fin/v1/' + ENDS['void'], b'{}', GOOD)[1])['detail'])

    def test_without_the_right_token(self):
        """Attacks 32 and 43: the door says no by itself, and nothing is used."""
        self.recovered()
        self.word('page', OLD)
        self.word('void', TWO)
        before = self.door.record()
        for auths in ([], ['Bearer x'], [TOKEN], GOOD * 2, ['Bearer x', *GOOD], [*GOOD, 'Bearer x'], ['bearer ' + TOKEN], ['Bearer  ' + TOKEN], ['Bearer \xff']):
            for path in (f'invoices/{OLD}/stripe-checkout', f'invoices/{NEW}/stripe-checkout', *ENDS.values()):
                self.assertEqual(self.asks(path, auths=auths), 401, (auths, path))
        self.assertEqual((self.door.record(), money_hold.asked(self.root)), (before, {}))
        self.assertEqual((self.page(), self.asks(ENDS['cancel'])), (True, True))

    def test_late_and_repeated_words(self):
        """Attacks 2, 5 and 31."""
        self.recovered()
        first = self.body('page', OLD)
        for _ in range(3):
            self.assertEqual(self.door.word(first)['done'], 'page')  # the answer was lost
        self.assertIs(self.page(), True)
        self.refuses(advice.SOMETHING_CHANGED, self.door.word, {**first, 'shown': 'x'})
        self.assertEqual((self.door.word(first)['done'], self.page()), ('page', 409))  # it was taken, and that is all that is said: it does not stand again
        self.word('page', OLD)
        self.refuses(advice.SOMETHING_CHANGED, self.door.word, first)
        self.finds('pi_1')
        settled = self.body('settled', 'pi_1')
        self.door.word(settled)
        self.word('settled-undo', 'pi_1')
        self.refuses(advice.SOMETHING_CHANGED, self.door.word, settled)
        self.assertEqual(self.door.record()['shut'], ['pi_1'])
        self.refuses(advice.SOMETHING_CHANGED, self.word, 'settled', 'pi_1', of='set-2')

    def test_before_the_yes(self):
        self.hold()
        self.assertEqual((self.page(), self.page(method='GET'), self.door.says()['good']), (409, 409, True))
        for do in ('page', 'void', 'line'):
            self.refuses(advice.FIRST_THE_YES, self.word, do, OLD)
        self.finds('pi_1')
        self.word('settled', 'pi_1')  # it moves no line: there is none
        self.assertEqual((self.door.record()['line'], self.door.record()['shut']), (None, []))
        self.refuses(advice.SOMETHING_CHANGED, self.door.yes, 1, SHA)
        self.yes()
        self.assertEqual(self.door.record()['line'], self.end())
        self.refuses(advice.NOTHING_TO_TAKE_BACK, self.word, 'settled-undo', 'pi_2')

    def test_the_record_goes_bad_before_the_yes(self):
        """The comparison of the yes has just sent all that it found, and the yes makes the record whole."""
        self.hold()
        for name in money_line.NAMES:
            (self.root / name).write_bytes(b'{')
        self.assertEqual(self.finds('pi_1')['good'], False)
        self.yes()
        self.assertEqual((self.door.says()['good'], self.door.record()['shut']), (True, ['pi_1']))

    def test_a_payment_without_an_invoice(self):
        """Attacks 16, 17 and 18: it shuts for all, until the word for each of them; and then all that was ordered meanwhile is old."""
        for order in (('pi_1', 'pi_2'), ('pi_2', 'pi_1')):
            self.doCleanups()
            self.setUp()
            self.recovered()
            self.assertIs(self.page(NEW), True)
            self.finds('pi_1')
            self.refuses(advice.FIRST_SETTLED, self.word, 'page', OLD)
            self.word('void', OLD)  # the same work that was ordered twice can be voided
            self.finds('pi_1', 'pi_2')
            meanwhile = 'fin-inv-' + 'M' * 26
            self.invoice(meanwhile)
            self.assertIs(self.asks('invoices'), True)
            self.finds()  # the next comparison does not see them any more: that opens nothing
            self.word('settled', order[0])
            self.assertEqual([self.page(n) for n in (OLD, NEW, meanwhile)], [409] * 3)
            self.refuses(advice.NO_SUCH_PAYMENT, self.word, 'settled', order[0])
            self.word('settled', order[1])
            self.finds('pi_1', 'pi_2')  # they stand at Stripe as before
            after = 'fin-inv-' + 'P' * 26
            self.invoice(after)
            self.assertEqual([self.page(n) for n in (OLD, NEW, meanwhile, after)], [409, 409, 409, True])

    def test_settled_for_a_page_and_then_it_is_paid(self):
        """Attack 34."""
        self.recovered()
        self.finds('cs_1')
        self.word('settled', 'cs_1')
        self.finds('cs_1')
        self.assertEqual(self.page(NEW), 409)  # old by now
        self.invoice('fin-inv-' + 'P' * 26)
        self.assertIs(self.page('fin-inv-' + 'P' * 26), True)
        self.finds('pi_1')
        self.assertEqual(self.page('fin-inv-' + 'P' * 26), 409)
        self.word('settled', 'pi_1', 'cs_1')
        self.assertEqual(sorted(self.door.record()['settled']), ['cs_1', 'pi_1'])

    def test_a_request_of_before_hangs(self):
        """Attack 1 and 16. One mark for one word, though others hang after it; what the hanging one orders is old, and what is ordered after the word is new."""
        self.recovered()
        self.finds('pi_1')
        self.front.passed, self.front.hangs = 5, {5}
        body = self.body('settled', 'pi_1')
        with patch('time.monotonic', side_effect=itertools.count(1000, 30).__next__):
            for n in range(5):
                self.assertEqual(self.door.word(body), {'waits': True})
                self.front.passed += 1
                self.front.hangs.add(self.front.passed)
            self.assertEqual(self.door.record()['shut'], ['pi_1'])
            self.invoice(hanging := 'fin-inv-' + 'H' * 26)
            self.front.hangs.discard(5)
            self.assertEqual(self.door.word(body)['done'], 'settled')
        self.invoice(later := 'fin-inv-' + 'P' * 26)
        self.assertEqual([self.page(n) for n in (hanging, later)], [409, True])

    def test_the_last_one_ends_while_the_word_is_judged(self):
        """For both words that move the line."""
        for do in ('settled', 'line'):
            self.doCleanups()
            self.setUp()
            self.recovered()
            self.finds('pi_1', above=0 if do == 'settled' else 99)
            self.front.hangs, self.front.passed = {3}, 3
            self.assertEqual(self.word(do, 'pi_1'), {'waits': True})
            hanging = 'fin-inv-' + 'H' * 26
            with patch.object(self.front, 'since', lambda mark: self.invoice(hanging) is None):
                self.assertEqual(self.word(do, 'pi_1')['done'], do)
            if do == 'line':
                self.word('settled', 'pi_1')
            self.assertEqual(self.page(hanging), 409)

    def test_a_mark_of_yesterday(self):
        """The coordinator was killed while it waited. The same word a day later waits for those who are there now."""
        self.recovered()
        self.finds('pi_1')
        self.front.passed, self.front.hangs, body = 5, {5}, self.body('settled', 'pi_1')
        with patch('time.monotonic', return_value=1000):
            self.door.word(body)
        self.front.passed, self.front.hangs = 9, {9}
        with patch('time.monotonic', return_value=1000 + money_line.MARKED + 1):
            self.assertEqual(self.door.word(body), {'waits': True})

    def test_both_copies_bad(self):
        """Attacks 6, 33 and 42: all by word, orders wait, and it stays so until a person heals it. Then it stays healed."""
        number = money_hold.numbered('onboarding', 'again')
        order = b'{"request_id":"again"}'
        self.recovered()
        self.finds('pi_1', numbers=[number])
        self.assertEqual((self.asks('invoices', body=order), self.asks('invoices')), (409, True))
        self.refuses(advice.THE_LINE_IS_GOOD, self.word, 'line')
        seen = self.turn()
        for broken in (b'{', b'{}', b'[1]', b''):
            for name in money_line.NAMES:
                (self.root / name).write_bytes(broken)
            self.assertEqual((self.page(NEW), self.asks('invoices', body=order), self.asks('invoices'), self.door.says()['good']), (409, 503, 503, False))
        said = self.finds('pi_1', numbers=[number], above=seen)
        self.assertEqual((said['good'], said['turn'] > seen, said['shut']), (False, True, ['pi_1']))
        self.assertEqual((self.page(NEW), self.asks('invoices', body=order)), (409, 503))
        self.refuses(advice.FIRST_THE_LINE, self.word, 'settled', 'pi_1')
        self.refuses(advice.FIRST_SETTLED, self.word, 'page', OLD)
        self.word('line')
        self.assertEqual((self.door.says()['good'], self.asks('invoices', body=order), self.asks('invoices')), (True, 409, True))
        self.word('settled', 'pi_1')
        for above in (seen, self.turn()) * 5:
            self.again()
            self.assertTrue(self.finds('pi_1', above=above)['good'])

    def test_bad_and_no_lost_payment(self):
        """The record is not whole, and a word for one page works all the same."""
        self.recovered()
        for name in money_line.NAMES:
            (self.root / name).write_bytes(b'{')
        self.finds(above=9)
        self.word('page', NEW)
        self.assertEqual((self.page(NEW), self.page(NEW), self.door.says()['good']), (True, 409, False))

    def test_the_record_is_gone_and_an_older_volume(self):
        """Attack 35. Another sign of the recovery stands here; or the coordinator knows of it, and then it shuts."""
        self.recovered()
        for name in money_line.NAMES:
            (self.root / name).unlink()
        self.assertEqual((self.page(NEW), self.door.says()['good']), (409, False))
        (self.root / money_hold.ENDED).unlink()
        self.assertIs(self.page(NEW), True)  # nothing here says that there was a recovery
        (self.root / money_line.NAMES[0]).write_bytes(b'{')
        self.assertEqual(self.page(NEW), 409)  # but for this
        self.finds(above=0)
        self.assertEqual((self.door.says()['good'], self.door.record()['of'], len(twice.good(self.door.copies()))), (False, 'set-1', 2))
        for name in money_line.NAMES:
            (self.root / name).unlink()
        self.finds(above=7)
        self.assertEqual(self.page(NEW), 409)
        self.word('line')
        self.finds('pi_0', numbers=['n0'])
        self.word('settled', 'pi_0')
        self.word('settled-undo', 'pi_0')
        older = {n: (self.root / n).read_bytes() for n in money_line.NAMES}
        self.finds('pi_1')
        self.word('settled', 'pi_1')
        seen = self.turn()
        for n, raw in older.items():
            (self.root / n).write_bytes(raw)
        self.assertFalse(self.finds(above=seen)['good'])
        self.word('line')
        self.assertEqual([self.door.record()[k] for k in ('shut', 'numbers', 'settled')], [['pi_0'], ['n0'], {}])
        self.assertTrue(all(self.finds(above=n)['good'] for n in (seen, self.turn()) * 5))
        self.refuses('the door is of another recovery', self.finds, of='set-2')

    def test_a_log_that_is_shorter_or_another_one(self):
        self.recovered()
        for change in (lambda: self.x.lines.__delitem__(slice(1, None)), lambda: self.x.lines.insert(0, self.x.lines[0])):
            self.doCleanups()
            self.setUp()
            self.recovered()
            self.finds('pi_1')
            self.word('settled', 'pi_1')
            change()
            self.log()
            self.assertEqual((self.page(NEW), self.door.says()['good']), (409, False))
            self.word('line')
            self.assertEqual((self.door.says()['good'], self.door.record()['settled']), (True, {}))  # whether that word was of this log nobody knows: he says it again

    def test_half_a_line_and_a_log_that_cannot_be_read(self):
        """Attack 7."""
        self.recovered()
        path = self.root / 'fin_log.jsonl'
        path.write_bytes(path.read_bytes() + b'{"half')
        self.assertEqual((self.page(NEW), self.page()), (True, 409))
        self.word('page', OLD)
        real = Path.read_bytes
        for fails, goes in ((2, True), (3, 503)):
            left = [fails]

            def read(path_):
                if path_.name == 'fin_log.jsonl' and left[0]:
                    left[0] -= 1
                    raise OSError
                return real(path_)
            with patch.object(Path, 'read_bytes', read), patch('time.sleep'):
                self.assertEqual(self.page(NEW), goes)
        self.assertIs(self.page(), True)  # and no grant is used up by it

    def test_a_second_recovery(self):
        """Attack 20. The backup brings a record of the first one with it, or none; either way all of before is old."""
        for with_it in (True, False):
            self.doCleanups()
            self.setUp()
            self.recovered()
            self.word('page', OLD)
            if not with_it:
                for name in (*money_line.NAMES, money_hold.ENDED):
                    (self.root / name).unlink()
            self.again()
            self.hold('set-2')
            self.assertEqual((self.page(), self.door.record()['grants'], self.door.record()['of']), (409, {}, 'set-2'))
            self.yes()
            self.assertEqual([self.page(n) for n in (OLD, NEW)], [409, 409])

    def test_the_same_hold_again(self):
        """Killed after it: what was found stays."""
        self.hold()
        self.finds('pi_1')
        self.hold()
        self.assertEqual(self.door.record()['shut'], ['pi_1'])

    def test_a_year_later(self):
        """Attack 11: time does nothing here."""
        self.recovered()
        self.at += 400 * 86400
        self.assertEqual((self.page(), self.page(NEW)), (409, True))
        self.word('page', OLD)
        self.assertIs(self.page(), True)

    def test_what_is_found_twice_changes_nothing(self):
        """A busy hour does not make every word fail."""
        self.recovered()
        self.finds('pi_1', numbers=['n'])
        turn = self.turn()
        self.finds('pi_1', numbers=['n'])
        self.assertEqual(self.turn(), turn)

    def test_what_may_be_stored_can_be_read(self):
        """Attack 38: the coordinator reads Finance's log for each word. Whoever raises the one has to raise the other (capacity_policy.require_application_recovery)."""
        import re
        code = Path(capacity_policy.__file__).read_text()
        self.assertIn("ceiling=2*MIB if name in ('ledger','compliance') else MIB//2", code)
        self.assertEqual(len(re.findall('ceiling=', code)), 1)
        self.assertLess(2 * capacity_policy.MIB, recovery_owner.CAP)


class TwoCopies(Business):
    def states(self):
        """Every kind of writing: (name of it, what happens)."""
        return {
            'finds': lambda: self.finds('pi_2', numbers=['n2']), 'page': lambda: self.word('page', OLD), 'void': lambda: self.word('void', TWO), 'settled': lambda: self.word('settled', 'pi_1'),
            'settled-undo': lambda: self.word('settled-undo', 'pi_0'), 'not whole': lambda: self.finds(above=99), 'yes': lambda: self.door.yes(self.turn(), SHA), 'used': lambda: self.page(OLD)}

    def begin(self, name):
        self.doCleanups()
        self.setUp()
        self.recovered()
        self.finds('pi_0')
        self.word('settled', 'pi_0')
        if name == 'used':
            self.word('page', OLD)
        if name in ('settled', 'finds', 'settled-undo'):
            self.finds('pi_1')

    def open_ways(self):
        self.invoice(late := 'fin-inv-' + 'P' * 26)
        return {(path, auth[0][:6]) for auth in (GOOD,) for path in (f'invoices/{OLD}/stripe-checkout', f'invoices/{NEW}/stripe-checkout', f'invoices/{late}/stripe-checkout', *ENDS.values()) if self.asks(path, auths=auth) is True}

    def test_killed_between_the_two_writings(self):
        """Attacks 2 and 41. Whatever it was, the door is then open for nobody for whom it would not be open both before and after it; and the same order again ends it."""
        for name, happens in self.states().items():
            ways = {}
            for cut in ('before', 'after', 0, 1, 'healed'):
                self.begin(name)
                body = {k: v.read_bytes() for k, v in ((n, self.root / n) for n in money_line.NAMES)}
                if cut != 'before':
                    happens = self.states()[name]
                    happens()
                if cut in (0, 1, 'healed'):
                    lost = money_line.NAMES[cut if cut != 'healed' else 1]
                    (self.root / lost).write_bytes(body[lost])
                    self.again()
                if cut == 'healed':
                    self.finds('pi_9')  # the next writing makes them equal again
                    self.assertEqual(len({(self.root / n).read_bytes() for n in money_line.NAMES}), 1)
                    continue
                ways[cut] = self.open_ways()
            with self.subTest(name):
                for cut in (0, 1):
                    self.assertLessEqual(ways[cut], ways['before'] & ways['after'])

    def test_one_copy_bad(self):
        self.recovered()
        for n, name in enumerate(money_line.NAMES, 1):
            self.finds('pi_%d' % n)
            (self.root / name).write_bytes(b'{')
            self.assertEqual((len(self.door.record()['shut']), self.door.says()['good'], self.page(NEW)), (n, True, 409))
            self.finds('pi_%d0' % n)
            self.word('settled', 'pi_%d0' % n)
            self.assertEqual(len(twice.good(self.door.copies())), 2)

    def test_a_comparison_makes_a_bad_copy_good(self):
        """Also one that finds nothing new: a day later the other copy can go bad. It is no change, and where nothing is bad nothing is written."""
        self.recovered()
        self.finds('pi_1')
        turn, good = self.turn(), self.door.record()
        for raw in (b'{', canonical({**good, 'numbers': ['n1']})):
            (self.root / money_line.NAMES[1]).write_bytes(raw)
            self.finds('pi_1')
            copies = twice.good(self.door.copies())
            self.assertEqual((len(copies), copies[0] == copies[1], self.turn()), (2, True, turn))
        with patch.object(twice, 'write') as written:
            self.finds('pi_1')
        written.assert_not_called()

    def test_what_moves_money_and_what_does_not(self):
        """Each word hangs on it (touched): after such a line in Finance's log it is used up by nobody. A hold that the daily job reads again, a page that is only open, a break that is closed and a payout of Stripe move nothing."""
        paid = {'payment_intent': 'pi_1'}
        for name, (coll, key, rec), stands in (
                ('a receipt of nobody', ('receipts', 'rct_n', {'invoice_id': None, 'status': 'unapplied', 'stripe': {'payment_intent': 'pi_n'}}), False), ('a receipt that changes', ('receipts', 'rct_u', {'invoice_id': None, 'status': 'refunded', 'stripe': {'payment_intent': 'pi_u'}}), False),
                ('a dispute', ('stripe_disputes', 'du_1', {**paid, 'status': 'needs_response'}), False), ('a dispute of nobody', ('stripe_disputes', 'du_2', {'payment_intent': 'pi_x', 'status': 'needs_response'}), False), ('a page that is done', ('stripe_sessions', 'cs_9', {'invoice_id': OLD, 'status': 'complete', 'payment_intent': 'pi_9'}), False),
                ('a new break on it', ('breaks', 'brk_1', {'leg': 'stripe_refund_reversed', 'receipt_id': 'rct_1', 'status': 'open'}), False), ('a new break of nobody', ('breaks', 'brk_2', {'leg': 'stripe_unknown_session', 'status': 'open'}), False),
                ('a page that is only open', ('stripe_sessions', 'cs_8', {'invoice_id': OLD, 'status': 'open'}), True), ('a hold that is read again', ('breaks', 'brk_old', {'leg': 'compliance_hold', 'status': 'open', 'checked_at': 'x'}), True), ('a break that is closed', ('breaks', 'brk_old', {'leg': 'compliance_hold', 'status': 'resolved'}), True),
                ('a payout', ('receipts', 'rct_p', {'invoice_id': None, 'status': 'stripe_payout'}), True), ('a receipt of another invoice', ('receipts', 'rct_o', {'invoice_id': TWO, 'status': 'matched'}), True)):
            with self.subTest(name):
                self.setUp()
                self.put('breaks', 'brk_old', leg='compliance_hold', status='open')
                self.put('receipts', 'rct_u', invoice_id=None, status='unapplied', stripe={'payment_intent': 'pi_u'})
                self.put('receipts', 'rct_1', invoice_id=OLD, status='refunded', stripe=paid)
                self.recovered()
                self.word('page', OLD)
                self.put(coll, key, **rec)
                self.assertEqual(self.page(), True if stands else 409)

    def test_what_has_run_out_makes_room(self):
        """The record is a file with an end, and what is found has to fit into it: a word that was used or has run out a day ago goes."""
        self.recovered()
        self.word('page', OLD)
        self.at += money_line.DAY - 60
        self.finds('pi_1')
        self.assertEqual(list(self.door.record()['grants']), [OLD])
        self.at += 120
        self.finds('pi_2')
        self.assertEqual(self.door.record()['grants'], {})

    def test_each_field(self):
        """Attack 44, in both directions."""
        base = {**money_line.fresh('s', 5), 'line': '4-aa', 'shut': ['a'], 'settled': {'x': 1}, 'numbers': ['n'], 'last': {'word': 'w', 'said': 1}, 'grants': {'i': dict.fromkeys(money_line.GRANT) | {'at': 1}}}
        for field, other, wanted in (('line', None, None), ('line', '10-bb', '10-bb'), ('whole', False, False), ('shut', ['b'], ['a', 'b']), ('shut', ['x'], ['a', 'x']), ('settled', {}, {}), ('numbers', ['m'], ['m', 'n']), ('last', None, None), ('turn', 6, 6), ('grants', {}, {}),
                                     ('grants', {'i': {**base['grants']['i'], 'used': 7}}, {'i': {**base['grants']['i'], 'used': 7}}), ('grants', {'i': {**base['grants']['i'], 'at': 9}}, {})):
            for a, b in ((base, {**base, field: other}), ({**base, field: other}, base)):
                got = money_line.stricter(a, b)
                self.assertEqual((got[field], money_line.fits(got)), (wanted, True), field)
                if field == 'shut' and other == ['x']:
                    self.assertEqual(got['settled'], {})
        self.assertEqual({k: money_line.stricter(base, {**base, 'of': 't'})[k] for k in ('whole', 'line')}, {'whole': False, 'line': None})

    def test_the_disk_is_full(self):
        """No page on the strength of what is only in memory."""
        self.recovered()
        self.word('page', OLD)
        with patch.object(twice, 'save', side_effect=OSError):
            self.assertEqual(self.page(), 409)
            with self.assertRaises(OSError):
                self.word('void', TWO)
        self.assertEqual((self.page(), self.asks(ENDS['cancel'])), (True, 409))


if __name__ == '__main__':
    unittest.main()
