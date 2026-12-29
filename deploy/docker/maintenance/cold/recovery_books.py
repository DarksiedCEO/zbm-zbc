"""May the services open on these restored books? Finance's journal against Stripe's own list of every movement of money (ADR 0062).

Any number of clients, any order, any age: no event is read, for Stripe forgets those. ``Books`` proves Finance's log and turns it into movements,
``Stripe`` reads the account whole, ``compare`` lays one against the other. What Stripe has and the books lack is listed with what to do about it,
never booked here: that is Finance's work. A disagreement is only this: money in the books that Stripe does not have, or has with another sum.

Each line of Stripe belongs to a thing (a payment, a refund, a dispute, a payout), and the state of the thing is read at Stripe. Only what is final can be
missing; what Finance books later by itself is ON ITS WAY. What is missing, on its way and disagrees explains the whole difference of the two balances, or
there is no report.

Finance books refunds as running totals, one key for each total, in the order in which it hears of them. So what it holds of one payment is compared
with the sums of Stripe's lines about it (``lacks``). Which flow, which account on the other side, which
invoice: that is judged by Finance's own checks when it starts, and not once more here. One thing is, ``pages``: does Finance know what a client has paid FOR? An
invoice whose payment or page at Stripe it does not know, or cannot settle, is held by its name (money_hold), until a fact read here ends it.
"""
from collections import defaultdict
from datetime import datetime
import hashlib
import itertools
import json
import re
import time

from advice import LOST_FOR_GOOD, WHOSE, GIVE_IT_BACK_AGAIN, BANK_FIRST, NOTHING_TO_DO, MONEY_OF_A_VOID, PAID_TWICE_AGAIN, BEFORE_A_VOID, BOOK_NOTHING, BRINGS_IT_TOO, BY_HAND, CLOSE_THE_PAGE, ENDS_BY_A_FACT, ENDS_UNPAID, ENDS_BY_THE_MONEY, NOT_ANEW, EVENT, ITS_INVOICE_IS_LOST, IT_STAYS, NEVER_BOOKED, LOOK_AT_THE_BANK, MAY_COME_LATER, NO_PAGE_AT_ALL, NOT_BY_HAND, ONE_ENTRY, PAID_TWICE, PAID_TWICE_BY_HAND, PAID_TWICE_NOT_BOOKED, PAYS_TWICE_SOON, THE_BANK_DECIDES, CLOSE_THE_BREAK, NOT_BOOKED_YET, SETTLED, TAKE_IT_BACK, WAYS

STRIPE_BALANCE = '1060'
PAGES, ROWS = 100, 100  # of one list
READ_AGAIN = 3  # money may move while the lists are read
LISTED = 400  # rows of one kind in a report
SUMS = 20000  # that are tried for one entry by hand
AGAIN = 29 * 86400  # seconds; so long Stripe sends an event again
READING = 3600  # seconds; no comparison takes longer. A page younger than that may only be too young for the log that was read
OLD_ONES = 'older than Finance'
CLOCKS = 600  # seconds between the clock of Stripe and that of Finance, at most
SHOW = 'show'  # once the services are open a disagreement is shown, not refused
PAID, GIVEN_BACK, FAILED, DISPUTED, PAID_OUT, OTHER = 'payment', 'refunds', 'failed payment', 'dispute', 'payout', 'other'
# The first part of Finance's idempotency keys on the Stripe balance: (what it is about, is it a fee). After it stands the payment, the payout, or Stripe's own
# line (txn_). A test reads them in Finance's code. An entry with any other key is one by hand.
KEYS = {'F13': (PAID, False), 'F13u': (PAID, False), 'F13f': (PAID, True), 'F7r': (GIVEN_BACK, False), 'F7rr': (GIVEN_BACK, False),
        'F13x': (FAILED, False), 'F13xf': (FAILED, True), 'F7': (DISPUTED, False), 'F7a': (DISPUTED, False), 'F7f': (DISPUTED, True), 'F7af': (DISPUTED, True),
        'F13p': (PAID_OUT, False), 'F13q': (PAID_OUT, False)}
ONCE = (PAID, PAID_OUT)  # one booking of a kind; of refunds there is one for each total
OF_A_START = ('lease', 'reconcile')  # lines that Finance writes when it starts: not of the time before the loss
# Whose line it is, by the name of its source: the list that has to have it
LISTS = {'ch_': 'charges', 'py_': 'charges', 're_': 'refunds', 'pyr_': 'refunds', 'du_': 'disputes', 'dp_': 'disputes', 'po_': 'payouts'}
TYPES = {'charge': PAID, 'payment': PAID, 'payment_failure_refund': FAILED, 'refund': GIVEN_BACK, 'payment_refund': GIVEN_BACK, 'refund_failure': GIVEN_BACK, 'payment_refund_failure': GIVEN_BACK}
UNDER_WAY, NEVER = ('pending', 'in_transit'), ('failed', 'canceled')
STATES = {'charges': ('succeeded', 'pending', 'failed'), 'refunds': ('succeeded', 'pending', 'requires_action', 'failed', 'canceled', None), 'payouts': ('paid', *UNDER_WAY, *NEVER)}
CLOSED = ('won', 'lost', 'warning_closed', 'prevented')  # disputes
FEES = ('stripe_fee', 'tax_fee', 'stripe_fx_fee')  # lines of their own that are a price of Stripe
STATES['sessions'] = ('open', 'complete', 'expired')
STATES['disputes'] = ('warning_needs_response', 'warning_under_review', 'needs_response', 'under_review', *CLOSED)
TOO_OLD = 'no event brings it any more'
# What Finance has written down of an event after which it read the thing at Stripe: here the thing was not final yet, or not there, and nothing could be booked
NOT_YET = '(?!payment_already_booked|payment_fail)payment_.*|unknown_.*|ignored_(?!no_payment).*'
CONTENT = ('entity', 'lines', 'memo_code', 'source', 'idempotency_key', 'reverses_entry_id', 'approval_ref')


class Refused(ValueError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def evidence_id(rk, event_type, payload_sha):
    """services/finance-py/src/intelligences/i10_evidence_audit.py; a test compares the two."""
    parts = str(rk).split('-')
    short = parts[1] if len(parts) >= 3 and parts[0] == 'fin' and re.fullmatch('[a-z0-9]{1,12}', parts[1]) else 'evd'
    return f"fin-{short}-{hashlib.sha256(f'{rk}|{event_type}|{payload_sha}'.encode()).hexdigest()[:40]}"


def cents(text):
    if type(text) is not str or not re.fullmatch(r'(0|[1-9][0-9]{0,12})\.[0-9]{2}', text):
        raise Refused('money of another form')
    return int(text.replace('.', ''))


# ---- Finance
class Books:
    """Finance's log, proven line by line against the ledger; then what it says of Stripe's balance. Every refusal here says that this copy proves nothing.
    works: Finance works while it is read, so the ledger, which is read after its log, may know more."""

    def __init__(self, raw, ledger_events, works=False):
        self.born, self.came = {}, {}  # when this log first had an invoice; in which line a receipt or an invoice came first
        self.kept, self.journal, self.booked_at, self.since, self.until, named, voids = defaultdict(dict), [], {}, None, None, {}, []
        events = {e.get('event_id'): e for e in ledger_events}
        if len(events) != len(ledger_events) or None in events:
            raise Refused('a ledger event twice or without a name')
        if not raw.endswith(b'\n'):
            raise Refused('the log of Finance is cut')
        previous, epoch = '0' * 64, None
        for seq, line in enumerate(raw.splitlines(), 1):
            try:
                record = json.loads(line)
                before, kind, data = record['prev_line_sha256'], record['kind'], record['data']
            except (ValueError, KeyError, TypeError):
                raise Refused('the log of Finance has another form') from None
            if before != previous:  # the anchor below proves the line, not that it is the one that was kept
                raise Refused('the chain of the log of Finance is broken')
            previous = hashlib.sha256(line).hexdigest()
            epoch = epoch or previous[:16]
            self.since = self.since or record.get('at')
            self.anchored(events.get(f'fin-log-{epoch}-{seq}-{previous[:40]}'), 'local_log_appended', 'fin-log', {'epoch': epoch, 'seq': seq, 'line_sha256': previous, 'kind': kind})
            for e in data.get('evidence', ()):
                named[e['event_id']] = {**e, 'seq': seq}
            for op, value in data.get('ops', ()):
                if op == 'put':
                    self.kept[value['coll']][value['id']] = value['rec']
                    self.came.setdefault((value['coll'], value['id']), seq)
                    if value['coll'] == 'invoices':
                        self.born.setdefault(value['id'], record.get('at'))
                elif op == 'journal':
                    self.journal.append(value)
                    self.booked_at[value['entry_id']] = record.get('at')
                elif op == 'reconcile':
                    voids.append((value.get('reconcile_event_id'), value.get('payload') or {}))
            if kind not in OF_A_START:
                self.until = record.get('at')
        self.end = f'{seq}-{previous}'  # which log this was, to its last line
        self.prove_journal(named, events)
        self.prove_the_other_way(ledger_events, named, voids, f'fin-log-{epoch}-{seq}-{previous[:40]}' if works else None)

    @staticmethod
    def anchored(event, kind, subject, payload):
        found = event and (event['department'], event['event_type'], event['subject_id'], event['payload_sha256'])
        if found != ('finance', kind, subject, digest(payload)):
            raise Refused('a line of Finance is not in the ledger')

    def prove_journal(self, named, events):
        heads, seen = {}, set()
        for e in self.journal:
            entity, flow, source = e['entity'], e['memo_code'], e['source']
            for once in (('entry', e['entry_id']), (entity, e['idempotency_key'])):
                if once in seen:
                    raise Refused('booked twice')
                seen.add(once)
            head = digest({k: v for k, v in e.items() if k != 'entry_sha256'})
            if e['prev_entry_sha256'] != heads.get(entity) or e['entry_sha256'] != head:
                raise Refused('the chain of the journal is broken')
            heads[entity] = head
            debit, credit = (sum(cents(line[side]) for line in e['lines']) for side in ('debit', 'credit'))
            if debit != credit or not debit:
                raise Refused('an entry of the journal is not balanced')
            evidence = named.get(e['ledger_event_id'], {})
            says = {'entry_id': e['entry_id'], 'entity': entity, 'flow': flow, 'total': f'{debit // 100}.{debit % 100:02d}',
                    'content_sha256': digest({k: e[k] for k in CONTENT}), 'lines': len(e['lines']), 'source_kind': source.get('kind'),
                    'source_id': source.get('id'), 'rk': evidence.get('rk'), 'seq': evidence.get('seq')}
            self.anchored(events.get(e['ledger_event_id']), 'journal_entry_posted', e['entry_id'], says)

    def prove_the_other_way(self, ledger_events, named, voids, last):
        """The ledger hears of a posting before Finance does it. One that the journal lacks is no money only if Finance has done it again under a new name (its name shows that), or if Andre has declared
        it void and the ledger knows that too. The same rule as Finance's own at its start (i10_evidence_audit.assess). last: the last line of the log; what the ledger knows after it is of now."""
        place = {e['event_id']: n for n, e in enumerate(ledger_events)}
        void = {x for eid, payload in voids if (known := ledger_events[place[eid]] if eid in place else {}).get('event_type') == 'reconcile' and known['payload_sha256'] == digest(payload) for x in payload['void_event_ids']}
        done, ours, self.attempted = {(e.get('rk'), e.get('event_type')) for e in named.values()}, {e['ledger_event_id'] for e in self.journal}, []
        for e in ledger_events:
            if e.get('department') != 'finance' or e.get('event_type') != 'journal_entry_posted' or e['event_id'] in ours or last and place[e['event_id']] > place[last]:
                continue
            if e['event_id'] not in void and not any(kind == e['event_type'] and evidence_id(rk, kind, e['payload_sha256']) == e['event_id'] for rk, kind in done):
                raise Refused('the ledger knows a booking that Finance lacks')
            self.attempted.append(e['event_id'])

    def movements(self):
        """-> {(what, whose, fee): cents}, {(line of Stripe, fee): cents}, [entries by hand]. An entry by hand and all its reversals are one thing with one sum; if that is nothing, it is not there."""
        by_id, totals, exact, active, by_hand = {e['entry_id']: e for e in self.journal}, defaultdict(int), defaultdict(int), defaultdict(int), {}
        for e in self.journal:
            moved = sum(cents(line['debit']) - cents(line['credit']) for line in e['lines'] if line['account'] == STRIPE_BALANCE)
            if e['entity'] != 'zbm' or not moved:
                continue
            first, sign = e, 1
            while first.get('reverses_entry_id') in by_id:  # a reversal belongs to what it takes back, however often
                first, sign = by_id[first['reverses_entry_id']], -sign
            prefix, _, rest = first['idempotency_key'].partition('|')
            whose = rest.split('|')[0]
            if prefix not in KEYS or not whose:
                n = by_hand.setdefault(first['entry_id'], {'entries': [], 'cents': 0, 'at': 0})
                n['entries'].append(e['entry_id'])
                n['cents'] += moved
                n['at'] = max(n['at'], seconds(self.booked_at[e['entry_id']]))
                continue
            what, fee = KEYS[prefix]
            if whose.startswith('txn_'):
                exact[whose, fee] += moved
                active[whose, fee] += sign
            else:
                totals[what, whose, fee] += moved
                active[prefix.rstrip('u') if what in ONCE else first['idempotency_key'], whose, fee] += sign
        if any(n > 1 for n in active.values()):
            raise Refused('booked twice')
        return {k: v for k, v in totals.items() if v}, {k: v for k, v in exact.items() if v}, [n for n in by_hand.values() if n['cents']]

    def heard(self, kind, names, since=None, status=None):
        """How many events of this kind about these things Finance has handled that could have booked a line, by what it wrote down of each. A time alone says nothing: a card
        that was declined and one that was taken lie a few seconds apart, and only the event of the second one books the payment."""
        return sum(r.get('object_id') in names and bool(re.fullmatch(kind, str(r.get('type')))) and not re.fullmatch(NOT_YET, str(r.get('status'))) and status in (None, r.get('status')) and (since is None or seconds(r.get('at')) >= since)
                   for r in self.kept['stripe_events'].values())

    def stands(self):
        """What must not get lost: named, for the report. It is in the restored bytes."""
        def ids(coll, wanted):
            return sorted(k for k, r in self.kept[coll].items() if wanted(r))[:LISTED]
        return {'held_invoices': ids('invoices', lambda r: r.get('held_compliance')), 'held_receipts': ids('receipts', lambda r: r.get('held_compliance')),
                'open_disputes': ids('stripe_disputes', lambda r: not r.get('finalized')), 'open_breaks': len(ids('breaks', lambda r: r['status'] in ('open', 'explained'))),
                'unread_events': ids('stripe_events', lambda r: r['status'] in ('unread', 'seen')), 'begun_and_never_booked': len(self.attempted)}

    def acceptances(self):
        """Legal's acceptance under every invoice that money came for."""
        paid = {r['invoice_id'] for r in self.kept['receipts'].values() if r.get('invoice_id')}
        refs = {i: self.kept['invoices'][i].get('legal_ref') or {} for i in paid}
        return {i: ref for i, ref in refs.items() if ref.get('acceptance_id')}


# ---- Stripe
def bare(x):
    return x.get('id') if isinstance(x, dict) else x


class Stripe:
    """One account, read whole. ``call``: Finance's own adapter; only GET is ever asked."""

    def __init__(self, call, account, live, sleep=time.sleep):
        self.call, self.account, self.live = call, account, live
        self.check_account()
        for n in range(READ_AGAIN):
            self.lines = self.whole('/v1/balance_transactions')
            self.charges, self.refunds, self.disputes, self.payouts, self.sessions, self.payment_intents = (self.whole('/v1/' + x) for x in ('charges', 'refunds', 'disputes', 'payouts', 'checkout/sessions', 'payment_intents'))
            wrong, unnamed = self.adds_up()
            if not wrong and not unnamed:
                break
            sleep(2 * (n + 1))
        if wrong:
            raise wrong
        for name, states in STATES.items():
            if any(row.get('status') not in states for row in getattr(self, name).values()):
                raise Refused('Stripe names a state that this program does not know')
        self.check_account()

    def list_of(self, t):
        """The list that has to have the object of this line, or None."""
        source = str(bare(t.get('source')))
        return next((getattr(self, name) for start, name in LISTS.items() if source.startswith(start)), None)

    def has(self, path):
        """One thing by its name: is it there, whatever its list says?"""
        kind, status, _ = self.call('GET', path, query=[])
        if kind != 'ok' and status != 404:
            raise self.unread(path, status)
        return kind == 'ok'

    @staticmethod
    def unread(path, status):
        exc = Refused('Stripe does not let this key read') if status in (401, 403) else Refused('Stripe was not read')
        exc.names, exc.status = [f'{path.removeprefix("/v1/").replace("_", " ")} {status}'], status
        return exc

    def has_all_refunds_of(self, payment, books):
        """A refund that is not paid yet names no line, so nothing else shows that its list left it out: the payment itself says how much was given back, and each refund that Finance has heard of
        is asked for by its name. A list that is short is no word about the books."""
        listed = sum(f['amount'] for f in self.refunds.values() if (bare(f.get('payment_intent')) or bare(f.get('charge'))) == payment and f['status'] not in NEVER)
        given_back = sum(c['amount_refunded'] for c in self.charges.values() if (bare(c.get('payment_intent')) or c['id']) == payment and type(c.get('amount_refunded')) is int)
        heard = {str(r.get('object_id')) for r in books.kept['stripe_events'].values()}
        if given_back > listed or any(name.startswith(('re_', 'pyr_')) and name not in self.refunds and self.has('/v1/refunds/' + name) for name in sorted(heard)):
            raise Refused('a list of Stripe is short; ask again')

    def get(self, path, query=()):
        kind, status, value = self.call('GET', path, query=list(query))
        if kind != 'ok' or type(value) is not dict:
            raise self.unread(path, status)
        return value

    def check_account(self):
        if self.get('/v1/account').get('id') != self.account:
            raise Refused('the account of the request is not that of the Stripe key')
        self.balance()  # and its mode

    def balance(self):
        doc = self.get('/v1/balance')
        if doc.get('livemode') is not self.live:
            raise Refused('the mode of the request is not that of the Stripe key')
        rows = [b for part in ('available', 'pending') for b in doc.get(part, ())]
        if any(b['currency'] != 'usd' and b['amount'] for b in rows):
            raise Refused('there is money of another currency at Stripe')
        return sum(b['amount'] for b in rows)

    def whole(self, path):
        out, after = {}, None
        for _ in range(PAGES):
            page = self.get(path, [('limit', str(ROWS)), *([('starting_after', after)] if after else [])])
            rows = page.get('data')
            if page.get('object') != 'list' or type(page.get('has_more')) is not bool or type(rows) is not list or page['has_more'] and not rows:
                raise Refused('a list of Stripe is not whole')
            for row in rows:
                if type(row.get('id')) is not str or row['id'] in out or row.get('livemode', self.live) is not self.live:
                    raise Refused('a list of Stripe is not whole')
                out[row['id']] = row
            if not page['has_more']:
                return dict(reversed(out.items()))  # the oldest first
            after = rows[-1]['id']
        raise Refused('a list of Stripe is longer than this recovery reads')

    def adds_up(self):
        """-> (what is wrong with this reading or None, whether an object does not name its own line). Nothing was left out, nothing came in between, the other lists name no line that the list
        of lines lacks, and each line's own object is in its list. A list that is short is no word about the books."""
        for t in self.lines.values():
            if t['currency'] != 'usd':
                continue  # of an earlier business; its balance is nothing, or balance() refuses
            if type(t['amount']) is not int or type(t['fee']) is not int or t['net'] != t['amount'] - t['fee']:
                raise Refused('a line of Stripe has another form')
        self.about = {}  # line -> (what, whose)
        for rows, first, whose in ((self.charges, PAID, lambda r: bare(r.get('payment_intent')) or r['id']), (self.refunds, GIVEN_BACK, lambda r: bare(r.get('payment_intent')) or bare(r.get('charge')))):
            for row in rows.values():
                for k, what in (('balance_transaction', first), ('failure_balance_transaction', FAILED if first == PAID else first)):
                    if row.get(k):
                        self.about[bare(row[k])] = (what, whose(row))
        self.about.update({bare(t): (DISPUTED, d['id']) for d in self.disputes.values() for t in d['balance_transactions']})
        if set(self.about) - set(self.lines) or self.balance() != sum(t['net'] for t in self.lines.values() if t['currency'] == 'usd'):
            return Refused('the lists of Stripe do not add up to its balance'), False
        unnamed = False
        for t in self.lines.values():
            rows, source = self.list_of(t), bare(t.get('source'))
            if t['currency'] != 'usd' or rows is None or t['id'] in self.about:
                continue
            if source not in rows:
                exc = Refused('a list of Stripe is short; ask again')
                exc.names = [f'{source} of {t["id"]}']
                return exc, False
            what = DISPUTED if rows is self.disputes else TYPES.get(t['type'])
            if what:
                unnamed = True
                self.about[t['id']] = (what, source if what == DISPUTED else bare(rows[source].get('payment_intent')) or bare(rows[source].get('charge')) or source)
        return None, unnamed

    def movements(self):
        """{(what, whose, fee): [(line, cents), ...]}, each from the oldest to the newest."""
        out = defaultdict(list)
        for t in self.lines.values():
            if t['currency'] != 'usd':
                continue
            source = bare(t.get('source'))
            what, whose = self.about.get(t['id']) or ((PAID_OUT, source) if str(source).startswith('po_') else (OTHER, t['id']))
            for fee, moved in ((False, t['amount']), (True, -t['fee'])):
                if moved:
                    out[what, whose, fee].append((t['id'], moved))
        return out


# ---- one against the other
def some(rows, total):
    """The fewest rows that add up to the total, or None. rows: [(anything, cents)]."""
    sums = {0: ()}
    for n, (_, moved) in enumerate(rows):
        for so_far, which in list(sums.items()):
            there = sums.get(so_far + moved)
            if len(sums) < SUMS if there is None else len(which) + 1 < len(there):
                sums[so_far + moved] = (*which, n)
    return sums.get(total)


def lacks(rows, total):
    """Which of Stripe's rows the books lack that hold this total; None if it is the sum of none of them. All after the last row up to which it adds up; and if there is no such row, the fewest: today's
    Finance never books a refund that failed and was made again with the same sum, and goes on with the next one (its key is the running total)."""
    found, so_far = (rows if not total else None), 0
    for n, (_, moved) in enumerate(rows, 1):
        so_far += moved
        if so_far == total:
            found = rows[n:]
    if found is None:
        newest = rows[::-1]
        which = some(newest, so_far - total)
        found = which and [newest[n] for n in reversed(which)]
    return found


def match(by_hand, missing, ways):
    """Andre's own entries for what Finance does not book by itself. -> (what they are for, those that are for nothing at Stripe). ``missing`` loses what an entry is for. ``ways``: lines that are on their way.
    An entry cannot be for a line that is younger than itself. If the sums allow more than one answer, the louder one counts: rather something is missing than hidden."""
    done, left, lines = [], [], [*missing, *ways]

    def can(n, m):
        return m['at'] <= n['at'] + CLOCKS

    def take(entries, which, **more):
        done.append({'entries': [e for n in entries for e in n['entries']], 'cents': sum(n['cents'] for n in entries), 'for': [m['id'] for m in which], **more, 'of': entries, 'lines': which})
        for m in which:
            lines.remove(m)
            if m in missing:
                missing.remove(m)
    for n in sorted(by_hand, key=lambda n: n['at']):  # the oldest has the fewest to choose from
        same = [m for m in lines if m['cents'] == n['cents'] and can(n, m)]
        if same:
            take([n], [min(same, key=lambda m: (m in ways, m.get('by') != 'hand', m['at']))])
        else:
            left.append(n)
    for n in list(left):  # two that take each other back without saying so
        other = next((x for x in left if x['cents'] == -n['cents']), None)
        if n in left and other:
            left.remove(n)
            left.remove(other)
            take([n, other], [], cancel=True)
    for n in list(left):
        back = next((d for d in reversed(done) if d['cents'] == -n['cents'] and d['lines'][0] not in ways), None)
        if back:
            done.remove(back)
            left.remove(n)
            m = back['lines'][0]
            missing.append(m)
            lines.append(m)
            m['perhaps_booked_by'] = [*back['entries']]
            take([*back['of'], n], [], cancel=True)

    def several(entries):
        """Several lines: only those that wait for a hand, or all of one thing."""
        total, at = sum(n['cents'] for n in entries), max(n['at'] for n in entries)
        there = [m for m in lines if m['at'] <= at + CLOCKS]
        groups = defaultdict(list)
        for m in there:
            groups[m['what'], m['whose']].append(m)
        for rows in ([m for m in there if m.get('by') == 'hand'], *groups.values()):
            which = some([(m, m['cents']) for m in rows], total)
            if which:
                return [rows[i] for i in which]
        return None
    for n in list(left):
        which = several([n])
        if which:
            take([n], which, adds_up=True)
            left.remove(n)
    which = several(left) if left else None
    if which:
        take(left, which, adds_up=True)
        left = []
    for d in done:
        also = [m for m in missing if m['cents'] == d['cents'] and can(d['of'][0], m)]
        if also:
            d['could_also_be'] = [m['id'] for m in also][:LISTED]
            for m in also:
                m.setdefault('perhaps_booked_by', []).extend(d['entries'])
    return done, left


def on_its_way(kind, what, whose, name, cents, differs, state, at, payment=None):
    """differs: Stripe's part minus the part of the books, now."""
    return {'type': kind, 'what': what, 'whose': whose, 'id': name, 'payment': payment, 'cents': cents, 'differs': differs, 'state': state, 'at': at, 'do': BOOK_NOTHING}


def refunds_of(rest, total, loose):
    """What the books hold of one payment's refunds, against its lines and the refunds that have none (``loose``: a pending one may be in the books already; a failed one may still be there).
    -> (the lines that the books lack, the loose ones that they have), or (None, ()). With the fewest loose ones."""
    loose = sorted(loose, key=lambda f: f['created'])
    sets = itertools.chain.from_iterable(itertools.combinations(loose, n) for n in range(len(loose) + 1)) if len(loose) <= 10 else (tuple(loose[:n]) for n in range(len(loose) + 1))
    for some_of in sets:
        gone = lacks(rest, total + sum(f['amount'] for f in some_of))
        if gone is not None:
            return gone, some_of
    return None, ()


def compare(books, stripe, account, live, now, accepted=None, named=(), works=False, before=None):
    """named: the pages of the last report; works: Finance works while it is read. The report; or Refused. ``accepted``: the digest of the disagreements that Andre opens on, or SHOW."""
    (totals, exact, by_hand), theirs, clients = books.movements(), stripe.movements(), payers(books, stripe)
    missing, disagree, ways, loose, gone_and_back = [], [], [], defaultdict(list), {}
    for f in stripe.refunds.values():
        if not f.get('balance_transaction'):
            loose[bare(f.get('payment_intent')) or bare(f.get('charge'))].append(f)
    for key in sorted({*theirs, *totals, *((GIVEN_BACK, whose, False) for whose in loose)}):
        what, whose, fee = key
        rows, total, these = theirs.get(key, []), totals.get(key, 0), loose[whose] if what == GIVEN_BACK and not fee else []
        rest = [row for row in rows if exact.get((row[0], fee)) != row[1] or exact.pop((row[0], fee)) is None]
        gone, have = refunds_of(rest, total, these)
        if gone is None:
            if what == GIVEN_BACK:
                stripe.has_all_refunds_of(whose, books)
            disagree.append({'why': 'OTHER_SUM' if rows else 'NOT_AT_STRIPE', 'what': what, 'whose': whose, 'fee': fee, 'cents': sum(c for _, c in rest), 'booked_cents': total})
        if what == PAID_OUT and rest and not gone and not total:
            gone_and_back[whose] = rest
        for line, moved in gone or ():
            m = told(key, line, moved, books, stripe, now, clients)
            (missing if m['by'] != 'wait' else ways).append(m)
        for f in these:
            if f in have and f['status'] in NEVER:  # Finance took it off at once, and Stripe never did
                missing.append(advised({'type': 'refund that failed before it was paid', 'what': what, 'whose': whose, 'fee': False, 'id': f['id'], 'source': f['id'], 'payment': whose, 'cents': f['amount'], 'at': f['created']},
                                       'refund.failed', f['created'], books.heard('refund[.]failed', {f['id']}), now, clients))
            elif f in have or f['status'] in ('pending', 'requires_action'):
                ways.append(on_its_way('refund', what, whose, f['id'], -f['amount'], f['amount'] if f in have else 0, f['status'], f['created'], whose))
    disagree += [{'why': 'OTHER_SUM' if line in stripe.lines else 'NOT_AT_STRIPE', 'what': 'line', 'whose': line, 'fee': fee, 'cents': 0, 'booked_cents': moved} for (line, fee), moved in sorted(exact.items())]
    place = {line: n for n, line in enumerate(stripe.lines)}
    missing.sort(key=lambda m: (m['at'], place.get(m['id'], len(place)), m['fee']))  # as it happened
    since = seconds(books.since)
    missing = [never_booked(m, totals, clients, stripe) for m in missing]
    old_ways = [w for w in ways if w['id'] in stripe.lines and stripe.lines[w['id']]['created'] < since]
    ways = [w for w in ways if w not in old_ways]
    older, missing = earlier([*missing, *({**w, 'at': stripe.lines[w['id']]['created']} for w in old_ways)], since)
    came_and_went = []  # nobody can book it any more, and nothing of it is left: Finance books no payment that has failed
    for of in ('source', 'whose'):  # one charge; or all of the payment, if the client has paid once more
        for one in sorted({m[of] for m in missing if m['what'] == FAILED}):
            both = [m for m in missing if m[of] == one and m['what'] in (PAID, FAILED) and not m['fee']]
            if both and sum(m['cents'] for m in both) == 0:
                came_and_went += both
                missing = [m for m in missing if m not in both]
    one_way(missing)
    for whose, rows in gone_and_back.items():  # nothing is left of it at Stripe, but somebody has booked its going by hand: then its coming back is missing
        if any(n['cents'] == moved and stripe.lines[line]['created'] <= n['at'] + CLOCKS for n in by_hand for line, moved in rows[:1]):
            missing += [advised(row_of(stripe, PAID_OUT, whose, False, line, moved, None), None, stripe.lines[line]['created'], 0, now, clients) for line, moved in rows]
    hand, nothing = match(by_hand, missing, [w for w in ways if w['differs'] == w['cents']])
    for d in hand:
        d['may_come_later'] = any(m['payment'] or m['type'] == OLD_ONES for m in d['lines'])  # an event of tomorrow makes Finance read the whole payment, and then this is in the books twice
        coming = [w for w in d.pop('lines') if w in ways]
        for w in coming:  # it is in the books by hand, and Finance will book it once more
            w['differs'] = 0
            if w is coming[0]:
                missing.append({'type': 'by hand, and on its way', 'what': w['what'], 'whose': w['whose'], 'fee': False, 'id': d['entries'][0], 'source': None, 'payment': w['payment'], 'cents': 0, 'at': w['at'], 'by': 'hand',
                                'do': TAKE_IT_BACK % (d['entries'][0], w['id'])})
        d.pop('of')
    missing.sort(key=lambda m: (m['at'], place.get(m['id'], len(place)), m['fee']))
    disagree += [{'why': 'NOT_AT_STRIPE', 'what': 'by hand', 'whose': n['entries'][0], 'fee': False, 'cents': 0, 'booked_cents': n['cents']} for n in nothing]
    known, states = books.kept['stripe_disputes'], []
    for d in stripe.disputes.values():
        if (known.get(d['id']) or {}).get('status') != d['status'] and not any(m['whose'] == d['id'] for m in (*missing, *ways)):  # it moved without money
            # Stripe can still send what happened since the backup; what is older is only told, or the hold would never end
            (missing if now - seconds(books.until) < AGAIN and d['created'] >= seconds(books.since) and not decided(books, d['id']) and not lost_for_good(books, d['id']) else states).append(
                {'type': 'dispute', 'what': DISPUTED, 'whose': d['id'], 'fee': False, 'id': d['id'], 'source': None, 'payment': bare(d.get('payment_intent')), 'cents': 0, 'state': d['status'], 'at': d['created'], 'by': 'event',
                 'do': EVENT % f'the newest charge.dispute event of {d["id"]}'})
    for d in sorted(set(known) - set(stripe.disputes)):
        if stripe.has('/v1/disputes/' + d):
            raise Refused('a list of Stripe is short; ask again')
        disagree.append({'why': 'NOT_AT_STRIPE', 'what': DISPUTED, 'whose': d, 'fee': False, 'cents': 0, 'booked_cents': 0})
    if max(len(missing), len(disagree), len(states)) > LISTED:
        raise Refused('more is missing than a report can hold')
    ways += [on_its_way('charge', PAID, bare(ch.get('payment_intent')) or ch['id'], ch['id'], ch['amount'], 0, 'pending', ch['created'], bare(ch.get('payment_intent'))) for ch in stripe.charges.values() if ch['status'] == 'pending']
    at_stripe, in_the_books = sum(c for rows in theirs.values() for _, c in rows), booked(books)
    parts = {'missing_cents': sum(m['cents'] for m in missing), 'on_its_way_cents': sum(w['differs'] for w in ways), 'disagree_cents': sum(d['cents'] - d['booked_cents'] for d in disagree)}
    if at_stripe - in_the_books != sum(parts.values()):
        raise Refused('the comparison does not explain the whole difference')
    report = {'schema': 2, 'account': account, 'mode': 'LIVE' if live else 'TEST', 'compared_at': now, 'books_until': books.until, 'stripe_lines': len(stripe.lines),
              'stripe_balance_cents': at_stripe, 'booked_balance_cents': in_the_books, 'explained': {'difference_cents': at_stripe - in_the_books, **parts}, 'missing': missing, 'states': states, 'on_its_way': ways[:LISTED],
              'older_than_finance': older, 'came_and_went': came_and_went, 'by_hand': hand, 'disagree': disagree, 'stands': books.stands(),
              'not_known_here': LOOK_AT_THE_BANK % books.until}
    lines, before = int(books.end.split('-')[0]), before or {}
    report['numbers'] = numbers(books, stripe, now, before, works and not before.get('anew'))
    report['backup_lines'] = before.get('backup_lines') if works else lines  # so far the log of Finance came from the backup: what stands after it was made since the loss
    report['pages'] = pages(books, stripe, missing, now, named, works and not before.get('anew'), report['backup_lines'])
    homeless = {p['payment'] for p in report['pages'] if stands(p)} - {None}
    for m in missing:
        if m['payment'] in homeless:
            m['do'] = ITS_INVOICE_IS_LOST + m['do']
    report.update(**still_released(before, report['pages']), **stay_held(books, stripe, report['pages'], before), asked=[], surplus=surplus(books, stripe, report['pages'], {m['payment'] for m in (*missing, *ways)}), open_pages=can_be_paid(books, stripe, report['pages']))
    report['before_a_void'] = before_a_void(books.kept['breaks'], report['pages'], held_by_name(report))
    if disagree and accepted not in (SHOW, digest(disagree)):
        exc = Refused('books and Stripe disagree')
        exc.report, exc.accept = report, digest(disagree)
        raise exc
    return report


def still(raw, end):
    """Is what a check has read of this log still in it, to that line (``Books.end``), and has nothing been booked since? A log that was put back is shorter or another one. What moves no money
    may come: in a business that works there is always something, and no yes would ever fit."""
    lines, (n, _, name) = raw.splitlines(), str(end).partition('-')
    n = int(n) if re.fullmatch('[1-9][0-9]{0,8}', n) else 0
    if not 0 < n <= len(lines) or hashlib.sha256(lines[n - 1]).hexdigest() != name:
        return False
    try:
        return not any(op == 'journal' for line in lines[n:] for op, _ in json.loads(line)['data'].get('ops', ()))
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def seconds(at):
    return datetime.fromisoformat(at.replace('Z', '+00:00')).timestamp() if at else 0


def booked(books):
    return sum(cents(line['debit']) - cents(line['credit']) for e in books.journal if e['entity'] == 'zbm' for line in e['lines'] if line['account'] == STRIPE_BALANCE)


def yes_to(report):
    """What a yes names: what is missing, what disagrees, and from when on nobody knows. The same as long as these are the same, however often it is compared."""
    return digest({**{k: report[k] for k in ('account', 'mode', 'books_until', 'missing', 'disagree')}, 'held': sorted([p['invoice'], p['why'], stands(p)] for p in report.get('pages', ())), 'released': report.get('released', []), 'stay_held': report.get('stay_held', {})})


OURS = 'fin-inv-[0-9A-Z]{26}'  # the invoices of Finance; a test reads its code


def back_with_him(stripe, payment):
    """By refunds, and by disputes that we have lost."""
    back = sum(f['amount'] for f in stripe.refunds.values() if bare(f.get('payment_intent')) == payment and f['status'] == 'succeeded')
    back -= sum(t['amount'] for d in stripe.disputes.values() if bare(d.get('payment_intent')) == payment and d['status'] == 'lost' for t in d['balance_transactions'])
    return back


def held_of(stripe, payment):
    """What of it is with us, in cents."""
    charge = next(c for c in reversed(list(stripe.charges.values())) if bare(c.get('payment_intent')) == payment)
    return max(0, charge['amount'] - back_with_him(stripe, payment))


def with_us(stripe, payment):
    """Can money of this payment be with us, or still come? None: no. Its own state says it, as Finance's checkout reads it; a state that nobody knows holds. What is back with him in full is not with us."""
    if not payment:
        return None
    state = (stripe.payment_intents.get(payment) or {}).get('status')
    if state in ('canceled', 'requires_payment_method'):
        return None
    charge = next((c for c in reversed(list(stripe.charges.values())) if bare(c.get('payment_intent')) == payment), None)
    if state != 'succeeded' or charge is None:
        return 'pending'
    return None if charge['status'] == 'failed' or back_with_him(stripe, payment) >= charge['amount'] else 'succeeded'


def numbers(books, stripe, now, before, works):
    """The invoices that a page at Stripe names and that Finance's books do not have. Finance makes the number of an invoice out of that of the order, so the same number could come again, for another client. The door refuses it to everybody, for good:
    also when the money is back, settled or never came. So whatever stands in the books under a number is that invoice and no other."""
    known, pages_known = books.kept['invoices'], books.kept['stripe_sessions']
    there = {s['client_reference_id'] for s in stripe.sessions.values() if re.fullmatch(OURS, str(s.get('client_reference_id'))) and not (works and s['id'] not in pages_known and s['created'] > now - READING)}
    return sorted((there | set(before.get('numbers', ()))) - set(known))


def pages(books, stripe, missing, now, named=(), works=False, backup_lines=None):
    """The invoices that nobody may be asked to pay, each with the reason. One question: has the money of this payment, or of a page that can still be paid, a home in the books: an invoice that it is booked to, or can still be booked
    to. That Finance knows the page says nothing about that (item 59). A name of the last report leaves only by a fact of this reading."""
    invoices, known = books.kept['invoices'], books.kept['stripe_sessions']
    receipts = {(r.get('stripe') or {}).get('payment_intent'): r for r in books.kept['receipts'].values()}
    comes = {m['whose'] for m in missing if m['what'] == PAID}
    before, out = {p['page']: p for p in named}, {}

    def paid(payment):
        return with_us(stripe, payment)

    def home(payment):
        """Is it booked to an invoice? What was applied by hand to the invoice that was made in its place counts too, whether Stripe still lists the page or not."""
        r = receipts.get(payment) if payment else None
        booked = r and not str(r.get('status')).startswith('unapplied') and r.get('invoice_id')
        return bool(booked) and booked in invoices

    def stands_by_bank(invoice):
        """A bank line that Finance has booked to this invoice and that nobody has given back."""
        return any(r.get('invoice_id') == invoice and not r.get('stripe') and r.get('status') == 'matched' for r in books.kept['receipts'].values())

    def why(s):
        invoice, payment = s['client_reference_id'], bare(s.get('payment_intent'))
        # a page that is done and names no payment: nobody knows what comes of it
        state, receipt = paid(payment) or (None if payment or s['status'] != 'complete' else 'pending'), receipts.get(payment) if payment else None
        if lost(s):  # that its name is back ends nothing: only the money does
            if not state and s['status'] != 'open' or state and home(payment):
                return None
            return 'OPEN_PAGE_UNKNOWN' if not state else 'PAID_INVOICE_UNKNOWN' if invoice not in invoices else 'PAID_AND_UNAPPLIED' if receipt else 'PAID_PAGE_UNKNOWN'
        if (invoices.get(invoice) or {}).get('status') == 'paid':
            return None
        if not state and receipt and receipt.get('invoice_id') == invoice and stands_by_bank(invoice):  # this one was given back, and Finance has opened the invoice for it, although other money pays it (round 16, item 16)
            return 'PAID_AND_SHOWN_OPEN'
        if not state and s['status'] != 'open':
            return None
        if not state:
            return None if s['id'] in known else 'OPEN_PAGE_UNKNOWN'
        if receipt:
            # It was this invoice's, and a refund, a dispute or a failed debit has opened it again. The money says whether that is still so, not the receipt (round 16, item 12)
            if receipt.get('invoice_id') not in (None, invoice):
                return None
            return {'unapplied': 'PAID_AND_UNAPPLIED', 'refunded': 'PAID_AND_OPEN_AGAIN'}.get(receipt.get('status'), 'PAID_AND_SHOWN_OPEN')  # given back on purpose, and it failed; or it stands, also after a dispute that was won
        if state == 'succeeded' and payment and payment not in comes:  # it is here, and nothing is missing in the books: somebody has booked it by hand
            return 'PAID_BY_HAND'
        return None if s['id'] in known else 'PAID_PAGE_UNKNOWN'  # its event is still to come, and settles it only if Finance knows the page

    def lost(s):
        """One question: does Stripe name an invoice that Finance's books do not have, or have as void? Nothing can be booked to it. It can never be made again (numbers)."""
        return (invoices.get(s['client_reference_id']) or {'status': 'void'}).get('status') == 'void'

    def made_since(s, client):
        """The open invoices of this client that were made since the loss: one of them may be this very work, ordered anew before anybody read this."""
        return sorted(n for n, i in invoices.items() if n != s['client_reference_id'] and i.get('client_id') == client and i.get('status') not in ('paid', 'void') and since(books.came[('invoices', n)], seconds(books.born.get(n)), backup_lines, s['created']))

    def once_more(payment):
        if any(d['status'] not in CLOSED for d in stripe.disputes.values() if bare(d.get('payment_intent')) == payment):
            return '. ' + BANK_FIRST
        return '' if any(f['status'] == 'pending' for f in stripe.refunds.values() if bare(f.get('payment_intent')) == payment) else GIVE_IT_BACK_AGAIN

    def row(s, reason):
        invoice, payment, cents = s['client_reference_id'], bare(s.get('payment_intent')), s.get('amount_total')
        client = (invoices.get(invoice) or {}).get('client_id')
        anew = []
        do = f'nobody is asked for this money again: {WAYS[reason]}. ' + (ENDS_UNPAID if reason == 'OPEN_PAGE_UNKNOWN' else ENDS_BY_THE_MONEY if lost(s) else NOTHING_TO_DO if reason == 'PAID_AND_SHOWN_OPEN' else ENDS_BY_A_FACT + (once_more(payment) if reason == 'PAID_AND_OPEN_AGAIN' else ''))
        if not lost(s) and reason not in ('OPEN_PAGE_UNKNOWN', 'PAID_AND_SHOWN_OPEN'):
            anew = made_since(s, client)[:20]
            do += '. ' + NOT_ANEW + (': ' + ', '.join(anew) if anew else '')
        if lost(s):
            do += '. ' + NO_PAGE_AT_ALL + SETTLED % (payment or s['id'])
        return {'why': reason, 'invoice': invoice, 'anew': anew, 'lost': lost(s), 'client': client, 'buy': (invoices.get(invoice) or {}).get('media_buy_id'), 'cents': cents, 'made': time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(s['created'])), 'created': s['created'], 'page': s['id'], 'payment': payment, 'page_ends': s.get('expires_at'),
                'settled': (before.get(s['id']) or {}).get('settled'), 'do': do}
    for s in stripe.sessions.values():
        if not re.fullmatch(OURS, str(s.get('client_reference_id'))) or works and s['id'] not in before and s['id'] not in known and (bare(s.get('payment_intent')) or '') not in receipts and s['created'] > now - READING:
            continue  # not of Finance; or made while its log was being read: the next comparison knows it. If no report says what was there before, it is no such page
        reason = why(s)
        if reason:
            out[s['id']] = row(s, reason)
    for page, p in before.items():
        ends = home(p['payment']) or not p.get('lost') and (invoices.get(p['invoice']) or {}).get('status') == 'paid'
        if page not in stripe.sessions and not ends and (not p['payment'] or paid(p['payment'])):
            out[page] = p  # Stripe does not list it any more: that is no fact about it
    if len(out) > LISTED:
        raise Refused('more is missing than a report can hold')
    return sorted(out.values(), key=lambda p: (p['invoice'], p['page']))


def since(line, born, backup_lines, created):
    """Was this invoice made since the loss? It stands in Finance's log after the last line of the backup; or, if there was another loss since that page was made, it was made after the page. That is the only place where two clocks are laid against each other,
    with ten minutes to the safe side, and it decides nothing but what a person has to look at."""
    return backup_lines is not None and line > backup_lines or born > created - CLOCKS


def stay_held(books, stripe, rows, before):
    """What release.stays has put here when a person settled a lost payment: open invoices of which one may be for the same work. An entry leaves by a person's release that was given after it, by a void, or when it is paid. It only rests, and holds nothing, when all of the
    money that it was made for is back with the client and no lost payment stands. ``for``: the pages of these payments. let_go: {invoice: [the pages for which a person has released it]}. -> {'stay_held': ..., 'let_go': ...}"""
    invoices = books.kept['invoices']
    still_open = {n: i for n, i in invoices.items() if i.get('status') not in ('paid', 'void')}

    def back(page):
        s = stripe.sessions.get(page) or {}
        payment = bare(s.get('payment_intent'))
        return not with_us(stripe, payment) if payment else s.get('status') == 'expired'
    out, lost = {}, any(p['lost'] for p in rows)
    for n, i in sorted(before.get('stay_held', {}).items()):
        if n in still_open:
            out[n] = {**i, 'client': still_open[n].get('client_id'), 'cents': cents(still_open[n]['total']), 'rests': not lost and all(map(back, i['for']))}
    let_go = {n: [page for page in x if not back(page)] for n, x in before.get('let_go', {}).items() if n in still_open}  # item 92: if this money comes to us again, that is a new question
    return {'stay_held': out, 'let_go': {n: x for n, x in let_go.items() if x}}


def held_by_name(report):
    return {n: i for n, i in report.get('stay_held', {}).items() if not i['rests']}


def still_released(before, rows):
    """A release in the general hold answers for the payments that were named when it was given, and for no later one. One that is gone is forgotten: if it comes again (a refund that failed), it is a new question."""
    standing, here = {p['page'] for p in rows if stands(p)}, {p['page'] for p in rows if p.get('lost')}  # a settled one may be taken back
    kept = {n: sorted(here & set(x)) for n, x in before.get('released_for', {}).items() if here & set(x)}
    return {'released_for': kept, 'released': sorted(n for n, x in kept.items() if standing and standing <= set(x))}


TAKEN_BACK = ('refunded', 'charged_back', 'returned')  # receipts of Finance whose money no longer pays their invoice


def came_back(books, stripe, payment, receipt):
    """Andre has closed Finance's break for this payment, and that is his decision. Has Stripe given money of it to us after that: a refund that failed, a dispute that was won?"""
    closed = [seconds((b.get('resolution') or {}).get('at') or b.get('resolved_at')) for b in books.kept['breaks'].values() if b.get('receipt_id') == receipt and b.get('leg') == 'unapplied_cash' and b.get('status') == 'resolved']
    whose = {payment} | {n for n, d in stripe.disputes.items() if bare(d.get('payment_intent')) == payment}
    return bool(closed) and any(t['amount'] > 0 and t['created'] >= max(closed) for n, t in stripe.lines.items() if stripe.about.get(n, (None, None))[0] in (GIVEN_BACK, DISPUTED) and stripe.about[n][1] in whose)


def surplus(books, stripe, rows, moving=()):
    """Money for an invoice that was paid with other money: he pays twice. Nobody is asked for more, so nothing is held; but it stays named, from the time when it is still under way until it is back with him AND Finance's break for it
    is closed. A break that is only explained as a matter of timing ends nothing."""
    named, out = {p['payment'] for p in rows}, []
    receipts = {(r.get('stripe') or {}).get('payment_intent'): (n, r) for n, r in books.kept['receipts'].items()}
    waits = {b.get('receipt_id'): n for n, b in books.kept['breaks'].items() if b.get('leg') == 'unapplied_cash' and b.get('status') != 'resolved'}
    for s in stripe.sessions.values():
        payment, invoice = bare(s.get('payment_intent')), str(s.get('client_reference_id'))
        rec, (name, r) = books.kept['invoices'].get(invoice) or {}, receipts.get(payment) or (None, {})
        if not payment or payment in named or not re.fullmatch(OURS, invoice):
            continue
        state, row = with_us(stripe, payment), {'invoice': invoice, 'client': rec.get('client_id'), 'cents': s.get('amount_total'), 'payment': payment, 'receipt': name, 'break': waits.get(name) if name else None}
        if name is None:
            if state and rec.get('status') == 'paid':  # under way; or here, and in the books at most by hand (item 110)
                charge = next((c for c in reversed(list(stripe.charges.values())) if bare(c.get('payment_intent')) == payment), None)
                left = charge['amount'] - back_with_him(stripe, payment) if charge and state == 'succeeded' else s.get('amount_total')
                disputed = any(d['status'] not in CLOSED for d in stripe.disputes.values() if bare(d.get('payment_intent')) == payment)
                out.append({**row, 'left': left, 'do': PAYS_TWICE_SOON if state == 'pending' else THE_BANK_DECIDES if disputed else PAID_TWICE_NOT_BOOKED if payment in moving else PAID_TWICE_BY_HAND % (left // 100, left % 100, payment)})
        elif r.get('invoice_id') == invoice:  # it was Finance's own payment of this invoice. The money of it is with us, and the invoice is void, or was paid with other money too (round 16, items 12 and 14)
            others = [n for n, x in books.kept['receipts'].items() if x.get('invoice_id') == invoice and x.get('status') not in TAKEN_BACK]
            if state and (rec.get('status') == 'void' or rec.get('status') == 'paid' and (r.get('status') in TAKEN_BACK or others and max(others, key=lambda n: books.came[('receipts', n)]) != name)):
                left = held_of(stripe, payment)
                disputed = any(d['status'] not in CLOSED for d in stripe.disputes.values() if bare(d.get('payment_intent')) == payment)
                out.append({**row, 'left': left, 'do': THE_BANK_DECIDES if disputed else (MONEY_OF_A_VOID if rec['status'] == 'void' else PAID_TWICE_AGAIN) % (left // 100, left % 100, payment)})
        elif row['break'] is None and state and not r.get('invoice_id') and rec.get('status') == 'paid' and came_back(books, stripe, payment, name):
            left = held_of(stripe, payment)
            out.append({**row, 'left': left, 'do': PAID_TWICE_AGAIN % (left // 100, left % 100, payment)})
        elif row['break'] and not r.get('invoice_id') and rec.get('status') == 'paid':  # one that Finance does not know was not paid with other money (item 94)
            disputes = [d for d in stripe.disputes.values() if bare(d.get('payment_intent')) == payment]
            left = held_of(stripe, payment) if state else 0
            entry = next((e['entry_id'] for e in reversed(books.journal) if (payment in str(e.get('idempotency_key')) or str(e.get('idempotency_key')) in {'F7l|' + d['id'] for d in disputes}) and any(x['account'] in (STRIPE_BALANCE, '1300') and cents(x['credit']) for x in e['lines']) and e.get('memo_code') != 'F13f'), None)
            out.append({**row, 'left': left, 'do': THE_BANK_DECIDES if any(d['status'] not in CLOSED for d in disputes) else PAID_TWICE % (left // 100, left % 100, payment) if left else NOT_BOOKED_YET if payment in moving else CLOSE_THE_BREAK % (row['break'], row['break'], entry) if entry else NOT_BOOKED_YET})
    return sorted(out, key=lambda x: x['payment'])[:LISTED]


def is_open(report):
    """What still wants a person, in one place: whoever says that nothing is to be done, or that the watch is over, asks here. -> {what: how many}, only what there is."""
    rows = report.get('pages', ())
    out = {'lost': sum(map(stands, rows)), 'held': len({p['invoice'] for p in rows if p.get('why') != 'PAID_AND_SHOWN_OPEN'}), 'same_work': len(held_by_name(report)), 'twice': len(report.get('surplus', ()))}
    return {k: n for k, n in out.items() if n}


def before_a_void(breaks, rows, held=()):
    """Finance refuses to void any invoice while one of these is open, and it opens one for each payment through a page that it does not know. An invoice for the same work is to be voided, so whoever is told that is told this too: as long as a lost payment stands, as long as anything is held because it may be the same work (held), and as long as a row names an invoice that was ordered anew."""
    waits = sorted(n for n, b in breaks.items() if b.get('leg') == 'stripe_unknown_session' and b.get('status') == 'open')
    return {'breaks': waits[:40], 'read': BEFORE_A_VOID} if waits and (held or any(stands(p) or p.get('anew') for p in rows)) else None


def stands(p):
    """A payment, or a page that can still be paid, for an invoice that Finance does not know, or did not know when it was seen; and no person has said that it is settled."""
    return bool(p.get('lost')) and not p.get('settled')


def door(report):
    """What Finance's door has to know (money_hold). names: held by their names. all: as long as such a payment stands no page is made for any invoice, for nobody can know which one was made in the place of the lost one;
    but for those in ``free``, each released by a person. no_void, buys: the invoices that a payment itself names, and the media buys that end
    in a void of one: a void would let the work be ordered and charged anew while the money is on its way. names holds also what stays held after a word ``settled`` (release.stays). numbers: those of lost invoices, never used again (numbers)."""
    rows, released = report['pages'], set(report.get('released', ()))
    # who has paid twice has paid: once the one payment is given back Finance opens his invoice again, and until the next comparison nobody else would hold it (round 16, item 22)
    names, everything = {p['invoice'] for p in (*rows, *report.get('surplus', ()))} | set(held_by_name(report)), any(map(stands, rows)) or bool(report.get('one_copy'))  # an older copy may lack a payment that was lost since
    named = [p for p in rows if not p.get('settled')]
    return {'no_void': sorted({p['invoice'] for p in named}), 'buys': sorted({p['buy'] for p in named if p.get('buy')}), 'names': sorted(names), 'all': everything, 'free': sorted(released - names) if everything else [], 'numbers': list(report.get('numbers', ()))}


def can_be_paid(books, stripe, rows):
    """Pages that Finance knew at the backup and that are still open at Stripe, while a payment of a lost invoice stands: their clients have the address, and no door of ours stops them. A day at most."""
    if not any(map(stands, rows)):
        return []
    known, invoices = books.kept['stripe_sessions'], books.kept['invoices']
    out = [{'invoice': s['client_reference_id'], 'client': (invoices.get(s['client_reference_id']) or {}).get('client_id'), 'cents': s.get('amount_total'), 'page': s['id'], 'ends': s.get('expires_at'), 'do': CLOSE_THE_PAGE}
           for s in stripe.sessions.values() if s['status'] == 'open' and s['id'] in known and s['created'] <= seconds(books.until) + CLOCKS]
    return sorted(out, key=lambda p: (p['invoice'], p['page']))[:LISTED]


def earlier(missing, since):
    """What moved at Stripe before Finance wrote its first line, of an earlier business on the same account. Finance never hears of it: it is ONE thing that is missing, and one entry by hand ends it. If nothing of it is
    left at Stripe, nothing is missing. That holds in whatever state such a line is, also on its way: else the one entry would fit only until it arrives. -> (what the report says of it, or None; what is missing)."""
    old = [m for m in missing if m['at'] < since]
    if not old:
        return None, missing
    total, name = sum(m['cents'] for m in old), digest([(m['id'], m['cents']) for m in old])
    hand = ONE_ENTRY % to_1060(total)
    says = {'lines': len(old), 'cents': total, 'from': min(m['at'] for m in old), 'to': max(m['at'] for m in old), 'sha256': name, 'some_of_them': [{k: m[k] for k in ('type', 'id', 'cents', 'at')} for m in old[:20]],
            'what': 'these lines are older than the first line of the log of Finance'}
    one = {'type': OLD_ONES, 'what': OTHER, 'whose': None, 'fee': False, 'id': 'older-' + name[:16], 'source': None, 'payment': None, 'cents': total, 'at': says['to'], 'by': 'hand', 'do': f'{len(old)} lines are older than Finance itself: {hand}' + MAY_COME_LATER}
    return says, ([one] if total else []) + [m for m in missing if m['at'] >= since]


def to_1060(cents):
    return f'{"debit" if cents > 0 else "credit"} 1060 {abs(cents) // 100}.{abs(cents) % 100:02d}'


def advised(m, event, at, heard, now, clients):
    """What Andre can do about it, and only one way at a time: its event, as long as Stripe can send it and Finance has not heard it; by hand only after that. at: when the event was."""
    if event and not heard and now - at < AGAIN:
        return {**m, 'by': 'event', 'do': EVENT % f'{event} of {m["whose"]}' + NOT_BY_HAND}
    why = 'Finance has heard of it and does not book it by itself' if heard else TOO_OLD
    return {**m, 'by': 'hand', 'do': f'{why}: ' + in_two_lines(m, clients) + (MAY_COME_LATER if m['payment'] else '')}


def other_side(m, clients):
    """The account against 1060. For a fee, a dispute and a payout it is the one that Finance itself takes (svc_stripe.py). Finance takes no correction on 2070, its account for money without an invoice: so what a client has paid or got back stands
    on his own account, whether an invoice was found for it or not. clients: {payment: client}. A line of a kind that nobody knows belongs where Andre says."""
    if m['fee']:
        return '5030' if m['what'] == DISPUTED else '5020'
    if m['what'] in (PAID, GIVEN_BACK, FAILED):
        return '1100 client:' + (clients.get(m['whose']) or WHOSE)
    return {DISPUTED: '1300', PAID_OUT: '1010'}.get(m['what']) or ('5020' if m['type'] in FEES else 'the account that it belongs to')


def payers(books, stripe):
    """{payment: client}, as far as Finance's books say it: by the invoice to which it is booked, or by the one that its page names."""
    out, invoices = {}, books.kept['invoices']
    for s in stripe.sessions.values():
        out[bare(s.get('payment_intent'))] = (invoices.get(s.get('client_reference_id')) or {}).get('client_id')
    for r in books.kept['receipts'].values():
        if r.get('invoice_id') in invoices:
            out[(r.get('stripe') or {}).get('payment_intent')] = invoices[r['invoice_id']].get('client_id')
    return out


def in_two_lines(m, clients):
    """The one entry, whole: both accounts, the sum, and the name at Stripe that goes into its notes."""
    side, _, money = to_1060(m['cents']).split()
    return BY_HAND % (f'{side} 1060 {money} and {"credit" if side == "debit" else "debit"} {other_side(m, clients)} {money}', m['id'])


def never_booked(m, totals, clients, stripe):
    """A bank debit that came and bounced before Finance had booked it: Finance reads the payment as failed and books nothing, whatever is sent again. What is left of it (the fees) waits for a hand."""
    if m['what'] not in (PAID, FAILED, GIVEN_BACK) or m['id'] not in stripe.lines or totals.get((PAID, m['whose'], False)):
        return m
    source = bare(stripe.lines[m['id']].get('source'))
    charge = stripe.charges.get(source) or stripe.charges.get(bare((stripe.refunds.get(source) or {}).get('charge'))) or {}
    if charge.get('status') != 'failed' or not charge.get('failure_balance_transaction'):
        return m
    return {**m, 'by': 'hand', 'do': f'{NEVER_BOOKED}: ' + in_two_lines(m, clients) + IT_STAYS}


def row_of(stripe, what, whose, fee, line, moved, payment):
    t = stripe.lines[line]
    return {'type': 'fee of ' + t['type'] if fee else t['type'], 'what': what, 'whose': whose, 'fee': fee, 'id': line, 'source': bare(t.get('source')), 'payment': payment, 'cents': moved, 'at': t['created']}


def lost_for_good(books, dispute):
    """Finance has closed it as lost, and refuses every event that says otherwise."""
    d = books.kept['stripe_disputes'].get(dispute) or {}
    return bool(d.get('finalized')) and d.get('status') == 'lost'


def decided(books, dispute):
    """Finance has heard of this dispute and answered with a break for Andre: no other event of it books anything, and none is asked for."""
    return books.heard('charge[.]dispute[.].*', {dispute}, status='dispute_anomaly_break')


def heard_of(what, whose, line, moved, books, stripe):
    """Has Finance handled an event that could have booked this line? If not, that event can still come, and nobody may book the line by hand. In doubt: no.
    Each refund makes one charge.refunded, which names only the charge: as many as there are refunds up to this one, or one that came clearly after it."""
    t, charges = stripe.lines[line], [c for c in stripe.charges.values() if (bare(c.get('payment_intent')) or c['id']) == whose]
    source, names, at = bare(t.get('source')), {whose, *(c['id'] for c in charges)}, t['created']
    if what == PAID and not whose.startswith('pi_'):
        return 1  # Finance books a payment by its payment intent only: of this one it ignores every event, for good
    if what == PAID:
        return books.heard('(payment_intent|charge)[.]succeeded', names)
    if what == FAILED:
        return books.heard('charge[.]failed', {source, *(c['id'] for c in charges if bare(c.get('failure_balance_transaction')) == line)})
    if what != GIVEN_BACK:
        return 0
    if moved > 0:
        return books.heard('refund[.]failed', {source})
    made = sum(f['created'] <= at for f in stripe.refunds.values() if (bare(f.get('payment_intent')) or bare(f.get('charge'))) == whose)
    return books.heard('refund[.].*|charge[.]refund[.].*', {source}, at) or books.heard('charge[.]refunded', names) >= made or books.heard('charge[.]refunded', names, at + CLOCKS)


def one_way(missing):
    """One way for one payment. An event about it makes Finance read all of it: the payment, and with it what was given back; an event of its dispute brings only a payment that is not booked.
    So as long as one such event can come, nothing of these is booked by hand, however old it is."""
    by_event = [m for m in missing if m['by'] == 'event']
    unbooked = {m['whose'] for m in missing if m['what'] == PAID}
    for m in missing:
        if m['by'] == 'hand' and TOO_OLD in m['do'] and m['what'] in (PAID, GIVEN_BACK):
            brings = next((e for e in by_event if e['payment'] == m['payment'] and (e['what'] in (PAID, GIVEN_BACK) or e['what'] == DISPUTED and m['payment'] in unbooked)), None)
            if brings:
                m.update(by='event', do=BRINGS_IT_TOO % brings['id'])


def told(key, line, moved, books, stripe, now, clients):
    """One line that the books lack, as Andre has to find it at Stripe: ``by`` 'event' or 'hand', and what to do. Or 'wait': the thing is on its way (on_its_way)."""
    what, whose, fee = key
    t = stripe.lines[line]
    source, at = bare(t.get('source')), t['created']
    payment = whose if what in (PAID, GIVEN_BACK, FAILED) else bare((stripe.disputes.get(whose) or {}).get('payment_intent'))
    kind = 'fee of ' + t['type'] if fee else t['type']
    event = {PAID: 'payment_intent.succeeded', GIVEN_BACK: 'charge.refunded' if moved < 0 else 'refund.failed', FAILED: 'charge.failed', DISPUTED: 'the newest charge.dispute event'}.get(what)
    state = None
    if what == PAID_OUT:
        po = stripe.payouts[whose]
        state, out = po['status'], [x['amount'] for x in stripe.lines.values() if bare(x.get('source')) == whose]
        if state in UNDER_WAY or state in NEVER and out == [moved]:  # it leaves when it is made and is booked when it arrives; or it has failed and is not back yet
            return {**on_its_way(kind, what, whose, line, moved, moved, state, at), 'by': 'wait'}
        event = 'payout.paid' if moved < 0 else 'payout.failed' if state == 'failed' else None  # Finance books no payout below zero, and none that was cancelled after the bank had shown it
        if type(po.get('arrival_date')) is int:
            at = max(at, min(po['arrival_date'], now))
        heard = event and books.heard(re.escape(event), {whose})
    elif what == DISPUTED:
        state = stripe.disputes[whose]['status']
        heard = books.heard('charge[.]dispute[.]funds_' + ('withdrawn' if t['amount'] < 0 else 'reinstated'), {whose}) or books.heard('charge[.]dispute[.].*', {whose}, at + CLOCKS) or decided(books, whose)
    else:
        heard = heard_of(what, whose, line, moved, books, stripe)
    if what == DISPUTED and t['amount'] > 0 and lost_for_good(books, whose):
        # Finance has booked the loss for good and refuses every event of it. What it took from then (F7l) is given back there: 1300 has been empty since (round 16, item 13)
        took = next((x['account'] for e in books.journal if e.get('idempotency_key') == 'F7l|' + whose for x in e['lines'] if cents(x['debit'])), None)
        m = row_of(stripe, what, whose, fee, line, moved, payment)
        return {**m, 'by': 'hand', 'do': LOST_FOR_GOOD + in_two_lines(m if fee else {**m, 'fee': True} if took == '5030' else {**m, 'what': FAILED, 'whose': payment}, clients)}
    if what == DISPUTED and state not in CLOSED and not heard and now - at >= AGAIN:
        return {**on_its_way(kind, what, whose, line, moved, moved, state, at, payment), 'by': 'wait'}
    return advised(row_of(stripe, what, whose, fee, line, moved, payment), event, at, heard, now, clients)
