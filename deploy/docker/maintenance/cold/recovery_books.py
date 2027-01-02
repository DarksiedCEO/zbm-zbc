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
invoice whose payment or page at Stripe it does not know, or cannot settle, is held by its name (money_hold), until a fact read here ends it. How much of the money of
one invoice is here is a sum (``sums``), and that sum is the judge: not the status of a receipt or of a break.
"""
from collections import defaultdict
from datetime import datetime
import hashlib
import itertools
import json
import re
import time

from advice import ITS_NAME, LOOK_FIRST, NAME_OF_ANOTHER, FITS_SEVERAL, SUM_OF_ANOTHER, TAKE_IT_OUT, THE_LOSS_BACK, BOTH_STAY, THE_LINE_FIRST, ASK_COMPLIANCE, ASK_WHOSE, HELD_BY_COMPLIANCE, IT_IS_NOT_DECIDED, IT_WAITS, LOOK_AT_IT, WON, LOST_FOR_GOOD, WHOSE, GIVE_IT_BACK_AGAIN, BANK_FIRST, NOTHING_TO_DO, MONEY_OF_A_VOID, BEFORE_A_VOID, BOOK_NOTHING, BRINGS_IT_TOO, BY_HAND, CLOSE_THE_PAGE, ENDS_BY_A_FACT, ENDS_UNPAID, ENDS_BY_THE_MONEY, NOT_ANEW, EVENT, ITS_INVOICE_IS_LOST, IT_STAYS, NEVER_BOOKED, LOOK_AT_THE_BANK, MAY_COME_LATER, NO_PAGE_AT_ALL, NOT_BY_HAND, ONE_ENTRY, PAID_TWICE, PAID_TWICE_NOT_BOOKED, PAYS_TWICE_SOON, THE_BANK_DECIDES, CLOSE_THE_BREAK, NOT_BOOKED_YET, SETTLED, TAKE_IT_BACK, WAYS

STRIPE_BALANCE = '1060'
PAGES, ROWS = 100, 100  # of one list
READ_AGAIN = 3  # money may move while the lists are read
LISTED = 400  # rows of one kind in a report
SUMS = 20000  # that are tried for one entry by hand
AGAIN = 29 * 86400  # seconds; so long Stripe sends an event again
READING = 3600  # seconds; no comparison takes longer. A page younger than that may only be too young for the log that was read
OLD_ONES = 'older than Finance'
CORRECTION = 'corr'  # before the request_id of Andre's entry, in its key
ANY_ACCOUNT = 'the account that it belongs to'  # Finance has none for a line of this kind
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
        """-> {(what, whose, fee): cents}, {(line of Stripe, fee): cents}, [entries by hand]. An entry by hand and all its reversals are one thing with one sum; if that is nothing, it is not there.
        name: the request_id of a correction. One that moves nothing on 1060 is there as well if it stands: it may carry the name of a line."""
        by_id, totals, exact, active, by_hand = {e['entry_id']: e for e in self.journal}, defaultdict(int), defaultdict(int), defaultdict(int), {}
        for e in self.journal:
            moved = sum(cents(line['debit']) - cents(line['credit']) for line in e['lines'] if line['account'] == STRIPE_BALANCE)
            if e['entity'] != 'zbm':
                continue
            first, sign = e, 1
            while first.get('reverses_entry_id') in by_id:  # a reversal belongs to what it takes back, however often
                first, sign = by_id[first['reverses_entry_id']], -sign
            prefix, _, rest = first['idempotency_key'].partition('|')
            whose = rest.split('|')[0]
            if not moved and prefix != CORRECTION:
                continue
            if prefix not in KEYS or not whose:
                n = by_hand.setdefault(first['entry_id'], {'entries': [], 'cents': 0, 'at': 0, 'name': rest if prefix == CORRECTION else '', 'sides': defaultdict(int)})
                for line in e['lines']:
                    if line['account'] != STRIPE_BALANCE:
                        n['sides'][f'{line["account"]} {line.get("subledger") or ""}'.strip()] += cents(line['debit']) - cents(line['credit'])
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
        by_hand = [{**n, 'sides': sides_of([n])} for n in by_hand.values()]
        return {k: v for k, v in totals.items() if v}, {k: v for k, v in exact.items() if v}, [n for n in by_hand if n['cents'] or n['sides']]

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


def whose_is(row):
    """Whose a charge, a refund or a dispute is: its payment (Stripe.finds_the_payments); a charge without one is its own. What names neither stands for itself, and compare says whether that can be."""
    return bare(row.get('payment_intent')) or bare(row.get('charge')) or row['id']


class Short(Refused):
    """Something has to be there, Stripe itself says that it is, and its list does not show it. Such a reading is no word about anything: nothing is judged by it, and nothing changes (round 18)."""


class Stripe:
    """One account, read whole. ``call``: Finance's own adapter; only GET is ever asked."""

    def __init__(self, call, account, live, sleep=time.sleep):
        self.call, self.account, self.live = call, account, live
        self.owner, self.asked = {}, {}  # finds_the_payments
        self.check_account()
        for n in range(READ_AGAIN):
            self.begun, self.gone = time.time(), set()
            self.lines = self.whole('/v1/balance_transactions')
            self.charges, self.refunds, self.disputes, self.payouts, self.sessions, self.payment_intents = (self.whole('/v1/' + x) for x in ('charges', 'refunds', 'disputes', 'payouts', 'checkout/sessions', 'payment_intents'))
            try:
                self.finds_the_payments()
                wrong, unnamed = self.adds_up()
                if not wrong:
                    self.names_all()
            except Short as exc:
                wrong = exc
            if not wrong and not unnamed:
                break
            sleep(2 * (n + 1))
        if wrong:
            raise wrong
        for kind, name in unnamed:  # a line of money that its own thing does not name. Is the list late? The thing itself says it. If it says the same, it will never name that line (a later fee of a dispute), and that stops nothing
            row, listed = self.one(f'/v1/{kind}/{name}'), getattr(self, kind)[name]
            if row is None or self.says(row) != self.says(listed):
                exc = Short('a list of Stripe is short; ask again')
                exc.names = [name]
                raise exc
        for name, states in STATES.items():
            if any(row.get('status') not in states for row in getattr(self, name).values()):
                raise Refused('Stripe names a state that this program does not know')
        self.check_account()

    @staticmethod
    def says(row):
        """Of a charge, a refund or a dispute: all that is read here and can change."""
        return [row.get(k) for k in ('status', 'amount', 'amount_refunded', 'disputed')], [bare(row.get(k)) for k in ('balance_transaction', 'failure_balance_transaction')], sorted(map(bare, row.get('balance_transactions') or ()))

    def list_of(self, t):
        """The list that has to have the object of this line, or None."""
        source = str(bare(t.get('source')))
        return next((getattr(self, name) for start, name in LISTS.items() if source.startswith(start)), None)

    def one(self, path):
        """One thing by its name, whatever its list says; None only if Stripe says that it does not know it. An answer that is not this thing is no answer."""
        kind, status, value = self.call('GET', path, query=[])
        if kind != 'ok' and status == 404:
            return None
        if kind != 'ok' or type(value) is not dict or value.get('id') != path.rpartition('/')[2]:
            raise self.unread(path, status)
        return value

    def has(self, path):
        return self.one(path) is not None

    def takes(self, kind, row):
        """It is there, and the list did not show it. Born while the lists were read: it belongs to this reading. Older: the list is short."""
        if row.get('created', 0) < self.begun - CLOCKS:
            exc = Short('a list of Stripe is short; ask again')
            exc.names = [row['id']]
            raise exc
        self.list_named(kind)[row['id']] = self.with_its_payment(row) if kind in ('refunds', 'disputes') else row

    def list_named(self, kind):
        return {'charges': self.charges, 'refunds': self.refunds, 'disputes': self.disputes, 'checkout/sessions': self.sessions, 'payment_intents': self.payment_intents}[kind]

    def expects(self, kind, name):
        """Something else names it: a list of Stripe, the books of Finance, or the last look. It is listed; or Stripe is asked for it. What Stripe does not know by its name either is ``gone``: then the one that named it was wrong, and that stops nothing."""
        if name and name not in self.list_named(kind) and name not in self.gone:
            row = self.one(f'/v1/{kind}/{name}')
            if row:
                self.takes(kind, row)
            else:
                self.gone.add(name)

    def asks_of(self, kind, **whose):
        """What belongs to one payment, asked for by that. Stripe may leave that field empty in the thing itself; a thing of another payment is no answer."""
        rows = list(self.whole('/v1/' + kind, whose.items()).values())
        if any(bare(x.get(k)) not in (None, v) for x in rows for k, v in whose.items()):
            raise Refused('a list of Stripe is not whole')
        return rows

    def with_its_payment(self, row, charge=None):
        """Stripe may leave payment_intent empty in a refund or a dispute. Its charge says it."""
        charge = bare(row.get('charge')) or charge
        if bare(row.get('payment_intent')) or not charge:
            return row
        self.expects('charges', charge)
        return {**row, 'charge': charge, 'payment_intent': bare(self.charges.get(charge, {}).get('payment_intent'))}

    def finds_the_payments(self):
        """For each refund and dispute. One that does not name its charge either is asked for the other way round: of every charge that had money, the newest first, until each has its owner. A charge does not have to say that it has one: after a
        refund that failed it says that nothing was given back. Each is asked once for the same names, however often the lists are read."""
        for kind, rows in (('refunds', self.refunds), ('disputes', self.disputes)):
            for name, row in list(rows.items()):
                rows[name] = self.with_its_payment(row, self.owner.get(name))
            nameless = {name for name, row in rows.items() if whose_is(row) == name}
            for c in list(self.charges.values())[::-1]:
                if nameless <= self.asked.get((kind, c['id']), set()) or c['status'] == 'failed' and not c.get('balance_transaction'):
                    continue
                self.asked[kind, c['id']] = set(nameless)
                for row in self.asks_of(kind, charge=c['id']):
                    if row['id'] in nameless:
                        nameless.remove(row['id'])
                        self.owner[row['id']] = c['id']
                        rows[row['id']] = self.with_its_payment(row, c['id'])

    def names_all(self):
        """The lists vouch for each other. A line of money names its thing (adds_up); what has no line is named here: a charge by its payment and a payment by its charge and its page, a refund and a dispute by their charge, a page by the mark that
        Finance's own checkout puts on each payment (stripe_incoming.py). A field only raises the question; the answer decides."""
        for pi in list(self.payment_intents.values()):
            self.expects('charges', bare(pi.get('latest_charge')))
        for row in [*self.charges.values(), *self.sessions.values()]:
            self.expects('payment_intents', bare(row.get('payment_intent')))
        disputed, back = {bare(d.get(k)) for d in self.disputes.values() for k in ('charge', 'payment_intent')}, defaultdict(int)
        for f in self.refunds.values():
            back[whose_is(f)] += f['amount'] if f['status'] not in NEVER else 0
        for c in list(self.charges.values()):
            whose = bare(c.get('payment_intent')) or c['id']
            for kind, asks in (('disputes', c.get('disputed') is True and not {c['id'], whose} & disputed), ('refunds', type(c.get('amount_refunded')) is int and c['amount_refunded'] > back[whose])):
                for row in self.asks_of(kind, charge=c['id']) if asks else ():
                    if row['id'] not in self.list_named(kind):
                        self.takes(kind, {**row, 'charge': c['id']})
        paged = {bare(s.get('payment_intent')) for s in self.sessions.values()}
        for name, pi in self.payment_intents.items():
            mark = pi.get('metadata') or {}
            if name not in paged and mark.get('entity') == 'zbm' and re.fullmatch(OURS, str(mark.get('invoice_id'))):
                for row in self.asks_of('checkout/sessions', payment_intent=name):
                    if row['id'] in self.sessions:  # it was open when the list was read, and is paid now
                        self.sessions[row['id']] = row
                    else:
                        self.takes('checkout/sessions', row)
                    break
                else:  # a payment of our invoice, and no page: it stands for the page
                    self.sessions[name] = {'id': name, 'client_reference_id': mark['invoice_id'], 'status': 'complete', 'payment_intent': name, 'amount_total': pi.get('amount'), 'created': pi['created'], 'expires_at': None}

    @staticmethod
    def unread(path, status):
        exc = Refused('Stripe does not let this key read') if status in (401, 403) else Refused('Stripe was not read')
        exc.names, exc.status = [f'{path.removeprefix("/v1/").replace("_", " ")} {status}'], status
        return exc

    def has_all_refunds_of(self, payment, books):
        """A refund that is not paid yet names no line, so nothing else shows that its list left it out: the payment itself says how much was given back, and each refund that Finance has heard of
        is asked for by its name. A list that is short is no word about the books."""
        listed = sum(f['amount'] for f in self.refunds.values() if whose_is(f) == payment and f['status'] not in NEVER)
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

    def whole(self, path, query=()):
        out, after = {}, None
        for _ in range(PAGES):
            page = self.get(path, [('limit', str(ROWS)), *query, *([('starting_after', after)] if after else [])])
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
        """-> (what is wrong with this reading or None, {(list, name) of each thing that does not name its own line}). Nothing was left out, nothing came in between, the other lists name no line that the list
        of lines lacks, and each line's own object is in its list. A list that is short is no word about the books."""
        for t in self.lines.values():
            if t['currency'] != 'usd':
                continue  # of an earlier business; its balance is nothing, or balance() refuses
            if type(t['amount']) is not int or type(t['fee']) is not int or t['net'] != t['amount'] - t['fee']:
                raise Refused('a line of Stripe has another form')
        self.about = {}  # line -> (what, whose)
        for rows, first in ((self.charges, PAID), (self.refunds, GIVEN_BACK)):
            for row in rows.values():
                for k, what in (('balance_transaction', first), ('failure_balance_transaction', FAILED if first == PAID else first)):
                    if row.get(k):
                        self.about[bare(row[k])] = (what, whose_is(row))
        self.about.update({bare(t): (DISPUTED, d['id']) for d in self.disputes.values() for t in d['balance_transactions']})
        if set(self.about) - set(self.lines) or self.balance() != sum(t['net'] for t in self.lines.values() if t['currency'] == 'usd'):
            return Refused('the lists of Stripe do not add up to its balance'), ()
        unnamed = set()
        for t in self.lines.values():
            rows, source = self.list_of(t), bare(t.get('source'))
            if t['currency'] != 'usd' or rows is None or t['id'] in self.about:
                continue
            if source not in rows:
                exc = Refused('a list of Stripe is short; ask again')
                exc.names = [f'{source} of {t["id"]}']
                return exc, ()
            what = DISPUTED if rows is self.disputes else TYPES.get(t['type'])
            if what:
                unnamed.add((next(name for start, name in LISTS.items() if source.startswith(start)), source))
                self.about[t['id']] = (what, source if what == DISPUTED else whose_is(rows[source]))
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
def witnesses(books, before):
    """What has to be at Stripe, by Finance's books and by the last look: the pages of the invoices that are not paid, the payments that were booked, and the pages and payments by which the names at the door were judged. A name that is only a payment's stands for no page."""
    invoices = books.kept['invoices']
    for n, s in books.kept['stripe_sessions'].items():
        if (invoices.get(s.get('invoice_id')) or {}).get('status') not in (None, 'paid', 'void') and s.get('status') not in ('expired', 'payment_failed'):
            yield 'checkout/sessions', n
    for x in books.kept['receipts'].values():
        yield 'payment_intents', (x.get('stripe') or {}).get('payment_intent')
    for f in before.get('seen', {}).values():
        yield from (('checkout/sessions', n) for n in f['pages'] if not n.startswith('pi_'))
        yield from (('payment_intents', n) for n in f['payments'])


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


def fits(side, other):
    """Is this side of an entry the account (and the client) that a line of Stripe wants against 1060? ``other`` as in other_side."""
    return other == ANY_ACCOUNT or side == other or other.endswith(WHOSE) and side.startswith(other[:-len(WHOSE)])


def sides_of(entries):
    """What entries by hand move on all accounts but 1060: {account and client: cents}, without what they take back among themselves."""
    out = defaultdict(int)
    for n in entries:
        for side, moved in n['sides'].items():
            out[side] += moved
    return {side: moved for side, moved in out.items() if moved}


def label(m):
    """The name of a line in the request_id of its entry: that of Stripe. Payment and fee are two entries of one line."""
    return m['id'] + ('-fee' if m['fee'] else '')


def bare_name(name):
    """Without the -2, -3 and so on of an entry that was booked anew."""
    return re.fullmatch('(.*?)(-([2-9]|[1-9][0-9]+))?', name).group(1)


def next_name(m, used):
    """The first name of this line that no correction of Finance has: it takes each only once, also if the entry was taken back."""
    return next(name for n in range(1, len(used) + 2) if (name := label(m) + (f'-{n}' if n > 1 else '')) not in used)


def one_choice(rows, total):
    """Is there exactly one choice of these rows that adds up to the total? rows: [(anything, cents)]."""
    counts = {0: 1}
    for _, moved in rows:
        for so_far, ways in list(counts.items()):
            if so_far + moved in counts or len(counts) < SUMS:
                counts[so_far + moved] = min(2, counts.get(so_far + moved, 0) + ways)
    return counts.get(total) == 1


def match(by_hand, missing, ways, known=()):
    """Andre's own entries for what Finance does not book by itself. -> (what they are for; those of which nobody can say it, [(entry, why, the lines that it may be for)]; those that are for nothing at Stripe).
    ``missing`` loses what an entry is for. ``ways``: lines that are on their way. known: the names of all lines of Stripe.
    The facts of an entry come first: its sum, its accounts and its client have to be those of the line. Among several that fit, its name says which one (request_id, see label). Without a name, and if more than one fits, nobody guesses. An entry without the name of a line cannot be for one that is younger than itself. Rather something is missing than hidden."""
    done, left, lines = [], [], [*missing, *ways]

    def can(n, m):
        return m['cents'] == n['cents'] and (m['other'] == ANY_ACCOUNT or len(n['sides']) == 1 and fits(*n['sides'], m['other']))

    def might(n):
        return [m for m in lines if can(n, m) and m['at'] <= n['at'] + CLOCKS]

    def take(entries, which, **more):
        done.append({'entries': [e for n in entries for e in n['entries']], 'cents': sum(n['cents'] for n in entries), 'for': [m['id'] for m in which], **more, 'of': entries, 'lines': which})
        for m in which:
            lines.remove(m)
            if m in missing:
                missing.remove(m)
    open_lines, free = {label(m): m for m in lines}, []
    for n in sorted(by_hand, key=lambda n: n['at']):
        n['named'] = open_lines.get(n['name']) or open_lines.get(bare_name(n['name']))
        if n['named'] in lines and can(n, n['named']):
            take([n], [n['named']])
        else:
            (left if n['named'] or bare_name(n['name']).removesuffix('-fee') in known else free).append(n)

    def sure_of(n):  # there is an entry for each line that it may be for
        like = [x for x in free if x['sides'] == n['sides'] and might(x)]
        return n in like and len(might(like[-1])) <= len(like)
    while sure := next((n for n in free if sure_of(n)), None):
        free.remove(sure)
        take([sure], [min(might(sure), key=lambda m: m['at'])])
    left = [n for n in [*left, *free] if n['cents'] or n['named'] in lines]
    for n in list(left):  # two that take each other back without saying so
        other = next((x for x in left if x is not n and not sides_of([x, n])), None)
        if n in left and other:
            left.remove(n)
            left.remove(other)
            take([n, other], [], cancel=True)
    for n in list(left):
        back = next((d for d in reversed(done) if d['lines'] and not sides_of([*d['of'], n]) and d['lines'][0] not in ways), None)
        if back:
            done.remove(back)
            left.remove(n)
            m = back['lines'][0]
            missing.append(m)
            lines.append(m)
            m['perhaps_booked_by'] = [*back['entries']]
            take([*back['of'], n], [], cancel=True)

    def several(entries):
        """Several lines: all of one payment or thing; or of those that wait for a hand. Each account by itself. -> (the lines, is there no other choice), or None."""
        at, groups = max(n['at'] for n in entries), defaultdict(list)
        there = [m for m in lines if m['at'] <= at + CLOCKS]
        for m in there:
            groups[m['what'], m['whose']].append(m)

        def choice(rows):
            which, sure = [], True
            for side, moved in sides_of(entries).items():
                of = [(m, m['cents']) for m in rows if m not in which and fits(side, m['other'])]
                found = some(of, -moved)
                if not found:
                    return None
                which, sure = [*which, *(of[i][0] for i in found)], sure and one_choice(of, -moved)
            return which and (which, sure)
        fit = [c for c in map(choice, groups.values()) if c] or [c for c in [choice([m for m in there if m.get('by') == 'hand'])] if c]
        return (fit[0][0], fit[0][1] and len(fit) == 1) if fit else None

    def no_line():
        return [n for n in left if n in free and 'may_be' not in n]
    for entries in (*([n] for n in no_line()), None):  # each by itself, then all that are left
        entries = entries or no_line()
        which, sure = entries and several(entries) or ((), False)
        if sure:
            take(entries, which, adds_up=True)
            left = [n for n in left if n not in entries]
        elif which:
            for n in entries:
                n['may_be'] = which
    unclear, nothing = [], []
    for n in left:
        if n['named'] in lines:
            unclear.append((n, NAME_OF_ANOTHER, [n['named']]))
        elif may_be := n in free and might(n) or n.get('may_be'):
            unclear.append((n, FITS_SEVERAL, may_be))
        elif same := [m for m in lines if m['cents'] == n['cents'] and m['at'] <= n['at'] + CLOCKS]:
            unclear.append((n, SUM_OF_ANOTHER, same))
        else:
            nothing.append(n)
    return done, unclear, nothing


def on_its_way(kind, what, whose, name, cents, differs, state, at, payment=None):
    """differs: Stripe's part minus the part of the books, now."""
    return {'type': kind, 'what': what, 'whose': whose, 'fee': False, 'id': name, 'payment': payment, 'cents': cents, 'differs': differs, 'state': state, 'at': at, 'do': BOOK_NOTHING}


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
    before = before or {}
    for kind, name in witnesses(books, before):
        stripe.expects(kind, name)
    for row in (*stripe.refunds.values(), *stripe.disputes.values()):  # one that is older than Finance is about no payment of ours, and one that never moved money and never will is about none
        lines = [row.get('balance_transaction'), row.get('failure_balance_transaction'), *(row.get('balance_transactions') or ())]
        if not bare(row.get('payment_intent')) and bare(row.get('charge')) in (None, *stripe.gone) and row['created'] >= seconds(books.since) and (any(lines) or row['status'] not in (*NEVER, *CLOSED)):
            exc = Refused('a refund or a dispute of Stripe names neither its payment nor a charge that Stripe knows, and no charge says that it is its own')
            exc.names = [row['id']]
            raise exc
    (totals, exact, by_hand), theirs, clients = books.movements(), stripe.movements(), payers(books, stripe)
    missing, disagree, ways, loose, gone_and_back = [], [], [], defaultdict(list), {}
    for f in stripe.refunds.values():
        if not f.get('balance_transaction'):
            loose[whose_is(f)].append(f)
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
        if any(n['cents'] == moved and stripe.lines[line]['created'] <= n['at'] + CLOCKS for n in by_hand if [*n['sides']] == ['1010'] for line, moved in rows[:1]):
            missing += [advised(row_of(stripe, PAID_OUT, whose, False, line, moved, None), None, stripe.lines[line]['created'], 0, now, clients) for line, moved in rows]
    for m in (*missing, *ways):
        m.setdefault('other', other_side(m, clients))
    used = {e['idempotency_key'].partition('|')[2] for e in books.journal if e['idempotency_key'].startswith(CORRECTION + '|')}
    for m in (*missing, *came_and_went):
        if m['by'] == 'hand':
            m['request_id'] = next_name(m, used)
            m['do'] = m['do'].replace(ITS_NAME, m['request_id'])
    hand, unclear, nothing = match(by_hand, missing, [w for w in ways if w['differs'] == w['cents']], {*stripe.lines, *stripe.refunds})
    for n, why, rows in unclear:  # it is in the books, and nobody can say for what: it goes out again, and until then its lines are missing
        its, theirs_ = n['entries'][-1], [m for m in rows if m in missing]
        for m in theirs_:
            m['do'] = LOOK_FIRST % its + m['do']
            m.setdefault('perhaps_booked_by', []).extend(n['entries'])
        missing.append({'type': 'by hand, and not clear', 'what': 'by hand', 'whose': its, 'fee': False, 'id': its, 'source': None, 'payment': None, 'cents': -n['cents'], 'at': n['at'], 'by': 'hand',
                        'do': why % (its, n['name'], ', '.join(f'{to_1060(moved)}'.replace('1060', side) for side, moved in {'1060': n['cents'], **n['sides']}.items() if moved), '; '.join(f'{m["id"]}: {in_figures(m["cents"], m["other"])}' for m in rows[:3])) + TAKE_IT_OUT % its})
    by_entry = {m['id'] for d in hand for m in d['lines']}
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
    lines = int(books.end.split('-')[0])
    report['numbers'] = numbers(books, stripe, now, before, works and not before.get('anew'))
    report['backup_lines'] = before.get('backup_lines') if works else lines  # so far the log of Finance came from the backup: what stands after it was made since the loss
    young = too_young(books, stripe, now, named) if works and not before.get('anew') else ()  # if no report says what was there before, no page is too young
    added = sums(books, stripe, missing, now, young, {p: n for n, f in before.get('seen', {}).items() for p in f['payments'] if p in stripe.gone}, by_entry)
    rows, report['looked'] = looked_at(pages(books, stripe, missing, named, added, young, report['backup_lines']), before)
    report['pages'], report['more_held'] = as_many(rows)
    report['log_end'] = books.end
    report['unheard'] = sorted(n for n, f in added.items() if (books.kept['invoices'].get(n) or {}).get('status') == 'paid' and unheard(books, stripe, now, f['payments'], missing, ways, theirs))
    report['quiet'] = sorted(n for n, f in added.items() if quietly(f) and (books.kept['invoices'].get(n) or {}).get('status') not in (None, 'paid', 'void'))
    homeless = {p['payment'] for p in report['pages'] if stands(p)} - {None}
    for m in missing:
        if m['payment'] in homeless:
            m['do'] = ITS_INVOICE_IS_LOST + m['do']
    report.update(**still_released(before, report['pages']), **stay_held(books, stripe, report['pages'], before), asked=[], surplus=surplus(books, stripe, added), open_pages=can_be_paid(books, stripe, report['pages']))
    by_name = set(door(report)['names'])
    report['seen'] = {n: {'pages': f['pages'], 'payments': sorted(f['payments'])} for n, f in added.items() if n in by_name and (f['pages'] or f['payments'])}  # what the next reading has to show, or to say that it is not there
    report['before_a_void'] = before_a_void(books.kept['breaks'], report['pages'], held_by_name(report))
    if disagree and accepted not in (SHOW, digest(disagree)):
        exc = Refused('books and Stripe disagree')
        exc.report, exc.accept = report, digest(disagree)
        raise exc
    return report


def still(raw, end):
    """Is what a check has read of this log still in it, to that line (``Books.end``), and has nothing been booked since? A log that was put back is shorter or another one. What moves no money
    may come: in a business that works there is always something, and no yes would ever fit."""
    n, lines = after(raw, end)
    try:
        return n > 0 and not any(op == 'journal' for line in lines[n:] for op, _ in json.loads(line)['data'].get('ops', ()))
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def after(raw, end):
    """-> (how many lines of this log were read then, 0 if it is another one; its lines)"""
    lines, (n, _, name) = raw.splitlines(), str(end).partition('-')
    n = int(n) if re.fullmatch('[1-9][0-9]{0,8}', n) else 0
    return n if 0 < n <= len(lines) and hashlib.sha256(lines[n - 1]).hexdigest() == name else 0, lines


def end_of(raw):
    lines = raw.splitlines()
    return f'{len(lines)}-{hashlib.sha256(lines[-1]).hexdigest()}' if lines else '0-'


def touched(raw, end, seen=None):
    """What stands in this log of Finance after that line, and money can hang on it: a receipt or a dispute that was written, a page that is done or names a payment, and a break or an invoice that was not there. Not a page that is only open, a hold that is
    read again, or a break that is closed. seen: {payment: invoice} from the last comparison. -> {'made': invoices that were not there, 'money': invoices, 'nobody': whether some of it can be laid to no invoice}; None if it is another log."""
    n, lines = after(raw, end)
    if not n and end != '0-':
        return None
    kept, later, made, by_hand = defaultdict(dict), [], set(), False
    try:
        for number, line in enumerate(lines, 1):
            for op, v in json.loads(line)['data'].get('ops', ()):
                if op != 'put':
                    by_hand = by_hand or number > n and op == 'journal' and str(v.get('idempotency_key')).startswith('corr|')  # it can bring back what an earlier one took away, and names no receipt
                    continue
                coll, name, rec, new = v['coll'], v['id'], v['rec'], v['id'] not in kept[v['coll']]
                kept[coll][name] = rec
                if number > n and coll == 'invoices' and new:
                    made.add(name)
                elif number > n and (coll == 'receipts' and rec.get('status') != 'stripe_payout' or coll == 'stripe_disputes' or coll == 'stripe_sessions' and (rec.get('payment_intent') or rec.get('status') == 'complete') or coll == 'breaks' and new):
                    later.append((coll, name))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    of_payment = {**(seen or {}), **{s['payment_intent']: s.get('invoice_id') for s in kept['stripe_sessions'].values() if s.get('payment_intent')}}

    def whose(coll, rec):
        if coll == 'breaks':
            kind, _, name = str(rec.get('subject')).removeprefix('zbm:').partition(':')
            of = {'invoice': name, 'dispute': whose('stripe_disputes', kept['stripe_disputes'].get(name) or {}), 'buy': next((n for n, x in kept['invoices'].items() if x.get('media_buy_id') == name), None)}.get(kind)
            return of or whose('receipts', kept['receipts'].get(rec.get('receipt_id')) or {})
        payment = rec.get('payment_intent') or (rec.get('stripe') or {}).get('payment_intent')
        by_receipt = next((x.get('invoice_id') for x in kept['receipts'].values() if payment and (x.get('stripe') or {}).get('payment_intent') == payment), None)
        return rec.get('invoice_id') or rec.get('reference_token') or by_receipt or of_payment.get(payment)
    money = [whose(coll, kept[coll][name]) for coll, name in later]
    return {'made': made, 'money': set(money) - {None}, 'nobody': by_hand or None in money}


def seconds(at):
    return datetime.fromisoformat(at.replace('Z', '+00:00')).timestamp() if at else 0


def booked(books):
    return sum(cents(line['debit']) - cents(line['credit']) for e in books.journal if e['entity'] == 'zbm' for line in e['lines'] if line['account'] == STRIPE_BALANCE)


def yes_to(report):
    """What a yes names: what is missing, what disagrees, and from when on nobody knows. The same as long as these are the same, however often it is compared."""
    return digest({**{k: report[k] for k in ('account', 'mode', 'books_until', 'missing', 'disagree')}, 'held': sorted([p['invoice'], p['why'], stands(p), digest(p.get('facts'))] for p in report.get('pages', ())), 'more_held': report.get('more_held', []), 'looked': {n: p['facts'] for n, p in report.get('looked', {}).items()}, 'released': report.get('released', []), 'stay_held': report.get('stay_held', {})})


OURS = 'fin-inv-[0-9A-Z]{26}'  # the invoices of Finance; a test reads its code


def with_us(of, payment):
    """Can money of this payment be with us, or still come? None: no. Its own state says it, as Finance's checkout reads it; a state that nobody knows holds. What is back with him in full, by refunds and by disputes that we have lost, is not with us. of: OfPayments."""
    state, charge = (of.states.get(payment) or {}).get('status'), of.charge.get(payment)
    if not payment or state in ('canceled', 'requires_payment_method'):
        return None
    if state != 'succeeded' or charge is None:
        return 'pending'
    back = of.back(payment) - sum(t['amount'] for d in of.disputes[payment] if d['status'] == 'lost' for t in d['balance_transactions'])
    return None if charge['status'] == 'failed' or back >= charge['amount'] else 'succeeded'


def numbers(books, stripe, now, before, works):
    """The invoices that a page at Stripe names and that Finance's books do not have. Finance makes the number of an invoice out of that of the order, so the same number could come again, for another client. The door refuses it to everybody, for good:
    also when the money is back, settled or never came. So whatever stands in the books under a number is that invoice and no other."""
    known, pages_known = books.kept['invoices'], books.kept['stripe_sessions']
    there = {s['client_reference_id'] for s in stripe.sessions.values() if re.fullmatch(OURS, str(s.get('client_reference_id'))) and not (works and s['id'] not in pages_known and s['created'] > now - READING)}
    return sorted((there | set(before.get('numbers', ()))) - set(known))


LOOK, WAITS_ON, UNDER_WAY_YET = 'LOOK_AT_IT', 'NOT_DECIDED', 'a payment'
OURS_SHOWN = ('PAID_AND_SHOWN_OPEN', 'PAID_AND_UNAPPLIED', 'PAID_BY_HAND')  # paid, and Finance shows it open: nothing is to be given back


class OfPayments:
    """What Stripe says of each payment: its newest charge, its refunds, its disputes. Read once: a business has thousands of them."""

    def __init__(self, stripe, now):
        self.states, self.now, self.charge, self.refunds, self.disputes = stripe.payment_intents, now, {}, defaultdict(list), defaultdict(list)
        for c in stripe.charges.values():
            self.charge[bare(c.get('payment_intent'))] = c
        for there, rows in ((self.refunds, stripe.refunds), (self.disputes, stripe.disputes)):
            for x in rows.values():
                there[bare(x.get('payment_intent'))].append(x)

    def back(self, payment):
        return sum(f['amount'] for f in self.refunds[payment] if f['status'] == 'succeeded')

    def money(self, payment, asked=0):
        """-> {'here': cents that are with us now, 'most': what is with us if all that is open ends well for us, 'waits': on what, 'odd': what Stripe does not say, and will not}. Only what is lost is final: what was won and has not come back can still come."""
        state, charge = (self.states.get(payment) or {}).get('status'), self.charge.get(payment)
        nothing = {'here': 0, 'most': 0, 'waits': [], 'touched': False, 'odd': None}
        if state in ('canceled', 'requires_payment_method') or state == 'succeeded' and charge and charge['status'] == 'failed':
            return nothing
        if state != 'succeeded' or charge is None or charge['status'] == 'pending':
            return {**nothing, 'most': charge['amount'] if charge else asked or 0, 'waits': [UNDER_WAY_YET]}
        odd = [f for f in self.refunds[payment] if f['status'] is None and self.now - f['created'] > AGAIN]
        waits = ['a refund'] * any(f['status'] not in ('succeeded', *NEVER) and f not in odd for f in self.refunds[payment])
        here = most = charge['amount'] - self.back(payment)
        for d in self.disputes[payment]:
            taken = -sum(t['amount'] for t in d['balance_transactions'])
            here, most = here - taken, most - (taken if d['status'] == 'lost' else 0)
            waits += ['a dispute'] if d['status'] not in CLOSED else [WON] if d['status'] != 'lost' and taken else []
        return {'here': here, 'most': most, 'waits': waits, 'touched': bool(self.disputes[payment] or self.refunds[payment]), 'odd': 'a refund of which Stripe says nothing' if odd else None}


def taken_back(entry, turned):
    """By an entry that turns round exactly this one, and stands itself. turned: {entry: [those that name it as reversed]}."""
    sides = lambda e, a, b: sorted((x['account'], x[a], x[b]) for x in e['lines'])
    return any(sides(e, 'debit', 'credit') == sides(entry, 'credit', 'debit') and not taken_back(e, turned) for e in turned.get(entry['entry_id'], ()))


def too_young(books, stripe, now, named):
    """Pages that were made while Finance's log was being read: the next comparison knows them."""
    known, there = books.kept['stripe_sessions'], {(x.get('stripe') or {}).get('payment_intent') for x in books.kept['receipts'].values()}
    before = {p['page'] for p in named}
    return {n for n, s in stripe.sessions.items() if n not in before and n not in known and (bare(s.get('payment_intent')) or '') not in there and s['created'] > now - READING}


def sums(books, stripe, missing, now, young=(), gone=None, hand=()):
    """One invoice, one sum (round 17, item 9). For each invoice that a page or a payment at Stripe, or a receipt of Finance, names: how much of its money is here, by Stripe and by the bank, and what can still move. -> {invoice: facts and ``state``}

    blocked: Compliance holds it. wait: the bank or Stripe decides. missing: a line of Stripe about it is not in the books; that comes first. free: nothing is here, and Finance shows it open. shown: all is here in one payment, and Finance shows it open.
    twice: he has paid it twice, whole, and Finance has matched the one; the other is a payment at Stripe of which nothing was ever given back or disputed, and Finance's break for it is open. close: what was paid twice is back, and Finance's break is open. silent: Finance shows it paid, and its own numbers say the same. Everything else is LOOK_AT_IT: no page, the
    numbers, and no advice; for an advice is given only where its way was walked to the end. gone: {payment: invoice} that were seen, and Stripe does not know them any more: money is never gone. hand: the lines that somebody has booked by hand."""
    invoices, known, moving = {n: x for n, x in books.kept['invoices'].items() if re.fullmatch(OURS, n)}, books.kept['stripe_sessions'], {m['payment'] for m in missing} - {None}
    receipts, turned = {(x.get('stripe') or {}).get('payment_intent'): (n, x) for n, x in books.kept['receipts'].items() if x.get('stripe')}, defaultdict(list)
    out = defaultdict(lambda: {'payments': {}, 'receipts': set(), 'bank': 0, 'by_finance': 0, 'pages': [], 'waits': [], 'known': True, 'held': False, 'breaks': {}, 'own': False})
    paid, of_payment = OfPayments(stripe, now), {}
    for e in books.journal:
        turned[e.get('reverses_entry_id')].append(e)
    entries, lines = {e['entry_id']: e for e in books.journal}, stripe.movements()
    for s in stripe.sessions.values():
        n, payment = str(s.get('client_reference_id')), bare(s.get('payment_intent'))
        name, x = receipts.get(payment) or (None, {})
        if s['id'] in young or not re.fullmatch(OURS, n) or x.get('invoice_id') not in (None, n):  # what Andre has applied to another one counts there
            continue
        f = out[n]
        f['pages'].append(s['id'])
        if payment:
            f['payments'][payment], of_payment[payment] = {**paid.money(payment, s.get('amount_total')), 'receipt': name}, n
            if f['payments'][payment]['most'] or f['payments'][payment]['waits']:
                f['known'] = f['known'] and s['id'] in known and name is None
        if s['status'] == 'complete' and not payment or s['status'] == 'open' and s['id'] not in known and not (payment and f['payments'][payment]['most']):
            f['waits'].append('a page')
    for payment, n in (gone or {}).items():
        out[n]['payments'].setdefault(payment, {'here': 0, 'most': 0, 'waits': [], 'touched': True, 'odd': 'a payment that Stripe does not know any more', 'receipt': None})
        of_payment.setdefault(payment, n)
    of_receipt, of_buy = {}, {'zbm:buy:' + str(x.get('media_buy_id')): n for n, x in invoices.items() if x.get('media_buy_id')}
    for name, x in books.kept['receipts'].items():
        n, payment = x.get('invoice_id') or x.get('reference_token'), (x.get('stripe') or {}).get('payment_intent')
        if payment and x.get('invoice_id') in invoices and payment not in out[n]['payments']:
            out[n]['payments'][payment], of_payment[payment] = {**paid.money(payment), 'receipt': name}, n
        if payment:
            n = of_payment.get(payment)
        if n not in invoices:
            continue
        f, amount = out[n], cents(x.get('amount') or '0.00')
        f['receipts'].add(name)
        of_receipt[name] = n
        f['held'] = f['held'] or bool(x.get('held_compliance'))
        if not payment and x.get('status') not in ('returned', 'stripe_payout') and not (x.get('entry_id') in entries and taken_back(entries[x['entry_id']], turned)):
            f['bank'] += amount
        if x.get('invoice_id') == n and x.get('status') != 'returned':
            f['by_finance'] += amount - sum(cents((x.get('stripe') or {}).get(k) or '0.00') for k in ('refunded', 'charged_back'))
            f['own'] = f['own'] or 'charged_back' in (x.get('stripe') or {})
    refused = {str(b.get('subject'))[7:] for b in books.kept['breaks'].values() if b.get('leg') == 'compliance_hold' and b.get('status') != 'resolved' and str(b.get('subject')).startswith('client:')}
    for n, rec in invoices.items():
        if rec.get('held_compliance') or rec.get('client_id') in refused and rec.get('status') not in ('paid', 'void'):
            out[n]['held'] = True
    for name, b in books.kept['breaks'].items():
        if b.get('status') == 'resolved':
            continue
        subject, x = str(b.get('subject')), books.kept['receipts'].get(b.get('receipt_id')) or {}
        disputed = bare((stripe.disputes.get(subject[12:]) or {}).get('payment_intent')) if subject.startswith('zbm:dispute:') else None
        whose = of_receipt.get(b.get('receipt_id')) or of_payment.get(disputed) or of_buy.get(subject) or (subject[12:] if subject.startswith('zbm:invoice:') else None)
        if whose in out and not (b.get('leg') == 'stripe_refund' and cents((x.get('stripe') or {}).get('refunded') or '0.00') == paid.back((x.get('stripe') or {}).get('payment_intent'))):  # Finance opens one for every refund, and only Andre closes it: if it says what Stripe says it is no news
            out[whose]['breaks'][name] = b
    for n, f in out.items():
        rec = invoices.get(n) or {}
        f['by_finance'] -= 0 if f['own'] else cents(rec.get('charged_back') or '0.00')  # an older Finance wrote it only on the invoice. It is one sum, however many receipts there are
        f['waits'] = sorted({*f['waits'], *(w for p in f['payments'].values() for w in p['waits'])})
        f.update(due=cents(rec['total']) if rec.get('total') else 0, finance=rec.get('status'), stripe=sum(p['here'] for p in f['payments'].values()), most=sum(p['most'] for p in f['payments'].values()) + f['bank'],
                 buy=books.kept['media_buys'].get(rec.get('media_buy_id')) or rec.get('media_buy_id'), missing=bool(moving & set(f['payments'])))
        f['here'], f['odd'] = f['stripe'] + f['bank'], sorted({p['odd'] for p in f['payments'].values()} - {None})
        f['known'] = f['known'] and not f['bank'] and sum(bool(p['most']) for p in f['payments'].values()) == 1  # and nothing else of it is here or can come
        f['state'] = judged(f, books.kept['receipts'], n)
        # Something is said about these three, so two things more have to be true: he is never told to give back more than what is here beyond what is due; and nothing of it is still to be heard, for that can turn it again
        if f['state'] in ('twice', 'close') and sum(f['payments'][p]['here'] for p in too_much(f, books.kept['receipts'], n)) > max(0, f['here'] - f['due']) or f['state'] in ('twice', 'close', 'shown') and unheard(books, stripe, now, f['payments'], (), (), lines, hand):
            f['state'] = LOOK
    return dict(out)


def judged(f, receipts, invoice):
    here, due, shows = f['here'], f['due'], f['finance']
    its = {n: p for n, p in f['payments'].items() if p['here']}
    ours = [p['here'] for p in its.values() if p['receipt'] and receipts[p['receipt']].get('invoice_id') == invoice] + [f['bank']] * bool(f['bank'])
    more = [p for p in its.values() if not (p['receipt'] and receipts[p['receipt']].get('invoice_id') == invoice)]
    waiting = {b.get('receipt_id') for b in f['breaks'].values() if b.get('leg') == 'unapplied_cash'}  # of money that Finance could place nowhere
    others = [b for b in f['breaks'].values() if b.get('leg') != 'unapplied_cash']
    back = {p['receipt'] for p in f['payments'].values() if not p['here']}
    if f['held']:
        return 'blocked'
    if f['waits']:
        return 'wait'
    if f['missing']:
        return 'missing'
    if f['odd']:
        return LOOK
    if not here and shows != 'paid':
        return 'free'
    if here == due and shows == 'issued' and not f['buy'] and not others and [p['here'] for p in its.values()] == [due] and waiting <= {p['receipt'] for p in its.values()}:
        return 'shown'
    if shows == 'paid' and not f['buy'] and not others and f['by_finance'] == due and ours == [due] and [p['here'] for p in more] == [due] and not more[0]['touched'] and waiting == {more[0]['receipt']}:  # a transfer that is one too many has a break of its own, and cannot be given back at Stripe; and a refund that failed is not booked by Finance when it is made again for the same total
        return 'twice'
    if shows == 'paid' and here == f['by_finance'] <= due and not others and not (f['buy'] and (type(f['buy']) is str or f['buy'].get('payment_refunded') or f['buy'].get('payment_disputed'))):
        return 'silent' if not waiting else 'close' if waiting <= back else LOOK
    return LOOK


def usd(n):
    return 'nothing' if not n else '%d.%02d USD' % divmod(n, 100) if n > 0 else 'minus %d.%02d USD' % divmod(-n, 100)


def shows(f):
    """The facts of one invoice, for a person and for the digest of his word."""
    return {**{k: f[k] for k in ('due', 'stripe', 'bank', 'finance')}, 'undecided': f['waits'] + f['odd'], 'breaks': sorted(f['breaks']), 'missing': f['missing'], 'compliance': f['held']}


def pages(books, stripe, missing, named, added, young=(), backup_lines=None):
    """The invoices that nobody may be asked to pay, each with the reason. One question: has the money of this payment, or of a page that can still be paid, a home in the books: an invoice that it is booked to, or can still be booked
    to. That Finance knows the page says nothing about that (item 59). A name of the last report leaves only by a fact of this reading."""
    invoices, known = books.kept['invoices'], books.kept['stripe_sessions']
    receipts = {(r.get('stripe') or {}).get('payment_intent'): r for r in books.kept['receipts'].values()}
    comes, of_stripe = {m['whose'] for m in missing if m['what'] == PAID}, OfPayments(stripe, 0)
    before, out = {p['page']: p for p in named if p['page']}, {}
    of_payment, paged = {p['payment']: p for p in before.values() if p['payment']}, {bare(s.get('payment_intent')) for s in stripe.sessions.values()}

    def paid(payment):
        return with_us(of_stripe, payment)

    def home(payment):
        """Is it booked to an invoice? What was applied by hand to the invoice that was made in its place counts too, whether Stripe still lists the page or not."""
        r = receipts.get(payment) if payment else None
        booked = r and not str(r.get('status')).startswith('unapplied') and r.get('invoice_id')
        return bool(booked) and booked in invoices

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
        if not state and receipt and receipt.get('invoice_id') == invoice and added[invoice]['bank'] >= added[invoice]['due']:  # this one was given back, and Finance has opened the invoice for it, although other money pays it (round 16, item 16)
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

    def once_more(invoice, payment):
        f = added[invoice]
        return '. ' + BANK_FIRST if 'a dispute' in f['payments'][payment]['waits'] else GIVE_IT_BACK_AGAIN % first_ask(f, invoices.get(invoice)) if f['state'] == 'missing' else ''

    def row(s, reason):
        invoice, payment, cents = s['client_reference_id'], bare(s.get('payment_intent')), s.get('amount_total')
        client, state = (invoices.get(invoice) or {}).get('client_id'), (added.get(invoice) or {}).get('state')
        anew = []
        do = f'nobody is asked for this money again: {WAYS[reason]}. ' + (ENDS_UNPAID if reason == 'OPEN_PAGE_UNKNOWN' else ENDS_BY_THE_MONEY if lost(s) else THE_LINE_FIRST if state == 'missing' and reason == 'PAID_AND_SHOWN_OPEN' else NOTHING_TO_DO if state == 'shown' and reason == 'PAID_AND_SHOWN_OPEN' else ENDS_BY_A_FACT + (once_more(invoice, payment) if reason == 'PAID_AND_OPEN_AGAIN' else ''))
        if not lost(s) and reason not in ('OPEN_PAGE_UNKNOWN', 'PAID_AND_SHOWN_OPEN'):
            anew = made_since(s, client)[:20]
            do += '. ' + NOT_ANEW + (': ' + ', '.join(anew) if anew else '')
        if state == 'blocked':
            do = HELD_BY_COMPLIANCE
        if lost(s):
            do += '. ' + NO_PAGE_AT_ALL + SETTLED % (payment or s['id'])
        return {'why': reason, 'invoice': invoice, 'anew': anew, 'lost': lost(s), 'client': client, 'buy': (invoices.get(invoice) or {}).get('media_buy_id'), 'cents': cents, 'made': time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(s['created'])), 'created': s['created'], 'page': s['id'], 'payment': payment, 'page_ends': s.get('expires_at'),
                'settled': (before.get(s['id']) or of_payment.get(payment) or {}).get('settled'), 'state': state, 'do': do}
    for s in stripe.sessions.values():
        if not re.fullmatch(OURS, str(s.get('client_reference_id'))) or s['id'] in young:
            continue
        reason, state = why(s), (added.get(s['client_reference_id']) or {}).get('state')
        if reason and (lost(s) or state in ('wait', 'missing') or state == 'shown' and reason in OURS_SHOWN):
            out[s['id']] = row(s, reason)
    for page, p in before.items():
        ends = home(p['payment']) or not p.get('lost') and (invoices.get(p['invoice']) or {}).get('status') == 'paid'
        if page not in stripe.sessions and p['payment'] not in paged - {None} and not ends and (paid(p['payment']) if p['payment'] else page not in stripe.gone):  # a page that Stripe does not know by its name either: nobody can pay by it
            out[page] = p  # Stripe does not list it any more: that is no fact about it
    rows = {p['invoice'] for p in out.values()}
    for n, f in added.items():
        rec = invoices.get(n)
        void = rec is not None and rec['status'] == 'void'
        if rec is None or void and not f['bank'] or n in rows and not void or f['state'] in ('free', 'silent', 'twice', 'close'):
            continue
        paid_already = rec['status'] == 'paid'
        if f['state'] == 'wait' and (WON not in f['waits'] and (f['most'] <= f['due'] or any(too_much(f, books.kept['receipts'], n))) if paid_already else quietly(f)) or f['state'] == 'missing' and (paid_already or quietly(f) or not f['here']) or f['state'] == 'blocked' and paid_already and not f['here']:
            continue  # what is paid too much is under surplus
        reason = WAITS_ON if f['state'] == 'wait' else LOOK
        do = HELD_BY_COMPLIANCE if f['state'] == 'blocked' else (IT_WAITS % ' and '.join(f['waits']) if reason == WAITS_ON else LOOK_AT_IT % (usd(f['due']), usd(f['stripe']), usd(f['bank']), rec['status'], ', '.join(sorted(f['breaks'])) or 'none'))
        out[n] = {'why': reason, 'invoice': n, 'anew': [], 'lost': False, 'client': rec.get('client_id'), 'buy': rec.get('media_buy_id'), 'cents': f['due'], 'made': '', 'created': 0, 'page': None, 'payment': None, 'page_ends': None, 'settled': None, 'state': f['state'], 'facts': shows(f), 'do': do}
    if sum(p['lost'] for p in out.values()) > LISTED:
        raise Refused('more is missing than a report can hold')
    return sorted(out.values(), key=lambda p: (p['invoice'], p['page'] or ''))


def looked_at(rows, before):
    """A person has looked at the numbers of one invoice and has said that they are right as they are (release). That holds for exactly these numbers. -> (the rows that are left, {invoice: the row that he has seen})"""
    seen = {p['invoice']: p for p in rows if p['why'] == LOOK and not p['facts']['compliance'] and (before.get('looked', {}).get(p['invoice']) or {}).get('facts') == p['facts']}
    return [p for p in rows if p['invoice'] not in seen], seen


def paid_in_full(p):
    """A row of LOOK_AT_IT, and all that is due is here, or more. Whatever a person says about its numbers, nobody is asked for it: he would pay twice. Also if Finance shows it paid: when the one payment that it has matched is given back, it opens the invoice
    at that moment, and the next comparison may be a day away."""
    f = p['facts']
    return f['finance'] != 'void' and f['stripe'] + f['bank'] >= f['due']


def as_many(rows):
    """Every name goes to the door. The report shows as many rows as it takes, those of lost invoices before all others, and the names of the rest."""
    first = sorted(rows, key=lambda p: not p['lost'])[:LISTED]
    return [p for p in rows if p in first] if len(rows) > LISTED else rows, sorted({p['invoice'] for p in rows} - {p['invoice'] for p in first}) if len(rows) > LISTED else []


def quietly(f):
    """The ordinary bank debit: he has paid by a page that Finance knows, nothing else of it is here or can come, and it is under way or not in the books yet. It is everyday business, and nobody is told. But the real Finance makes a second page for it once
    it has heard that the first one is complete (svc_stripe.py looks only at pages that are open), and he would pay twice: so the door holds its name until the payment is final and booked. That can go when Finance is repaired."""
    return f['known'] and (f['state'] == 'wait' and f['waits'] == [UNDER_WAY_YET] or f['state'] == 'missing' and f['here'] > 0)


def first_ask(f, rec):
    """Before any money goes back: a client whom Compliance refuses gets nothing, and Finance's books do not say what Compliance says today."""
    return ASK_COMPLIANCE % rec['client_id'] if rec and rec.get('client_id') else ASK_WHOSE


def since(line, born, backup_lines, created):
    """Was this invoice made since the loss? It stands in Finance's log after the last line of the backup; or, if there was another loss since that page was made, it was made after the page. That is the only place where two clocks are laid against each other,
    with ten minutes to the safe side, and it decides nothing but what a person has to look at."""
    return backup_lines is not None and line > backup_lines or born > created - CLOCKS


def stay_held(books, stripe, rows, before):
    """What release.stays has put here when a person settled a lost payment: open invoices of which one may be for the same work. An entry leaves by a person's release that was given after it, by a void, or when it is paid. It only rests, and holds nothing, when all of the
    money that it was made for is back with the client and no lost payment stands. ``for``: the pages of these payments. let_go: {invoice: [the pages for which a person has released it]}. -> {'stay_held': ..., 'let_go': ...}"""
    invoices, of_stripe = books.kept['invoices'], OfPayments(stripe, 0)
    still_open = {n: i for n, i in invoices.items() if i.get('status') not in ('paid', 'void')}

    def back(page):
        s = stripe.sessions.get(page) or {}
        payment = bare(s.get('payment_intent'))
        return not with_us(of_stripe, payment) if payment else s.get('status') == 'expired'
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


def too_much(f, receipts, invoice):
    """The payments that Finance has not matched to it, or whose match is over, as far as their money is here or can come."""
    for payment, p in f['payments'].items():
        x = receipts.get(p['receipt']) or {}
        if p['most'] and not (x.get('invoice_id') == invoice and x.get('status') not in TAKEN_BACK):
            yield payment


def surplus(books, stripe, added):
    """Money for an invoice that was paid with other money, or is void: he pays twice. Nobody is asked for more; but it stays named, from the time when it is still under way until it is back with him AND Finance's break for it
    is closed. A break that is only explained as a matter of timing ends nothing. What is to be done is said only if the sum of the invoice is decided and nothing of it is missing (sums)."""
    out, receipts = [], books.kept['receipts']
    for n, f in added.items():
        rec = books.kept['invoices'].get(n) or {}
        if rec.get('status') not in ('paid', 'void') or f['state'] not in ('wait', 'missing', 'twice', 'close', *(('blocked', 'silent', LOOK) if rec['status'] == 'void' else ())):
            continue
        for payment, p in f['payments'].items():
            x = receipts.get(p['receipt']) or {}
            waits = next((b for b, y in f['breaks'].items() if y.get('leg') == 'unapplied_cash' and y.get('receipt_id') == p['receipt']), None) if p['receipt'] else None
            ours, left, do = x.get('invoice_id') == n, p['here'], None
            if rec['status'] == 'void':
                if ours and p['most']:
                    do = HELD_BY_COMPLIANCE if f['state'] == 'blocked' else THE_BANK_DECIDES if 'a dispute' in p['waits'] else IT_IS_NOT_DECIDED if p['waits'] else first_ask(f, rec) + MONEY_OF_A_VOID % (left // 100, left % 100, payment)
            elif f['state'] == 'close':
                do = the_step(books, stripe, payment, waits) if waits else None
            elif payment not in too_much(f, receipts, n):
                continue
            elif f['state'] == 'twice':
                do = first_ask(f, rec) + PAID_TWICE % (left // 100, left % 100, payment)
            elif f['most'] > f['due']:
                left = left or p['most']
                do = PAID_TWICE_NOT_BOOKED if f['state'] == 'missing' else PAYS_TWICE_SOON if 'a payment' in p['waits'] else THE_BANK_DECIDES if 'a dispute' in f['waits'] else IT_IS_NOT_DECIDED
            if do:
                out.append({'invoice': n, 'client': rec.get('client_id'), 'cents': f['due'], 'payment': payment, 'receipt': p['receipt'], 'break': waits, 'left': left, 'do': do})
    return sorted(out, key=lambda x: x['payment'])[:LISTED]


def the_step(books, stripe, payment, waits):
    """The money is back with him. The break of Finance is closed with the entry that says so."""
    disputes = {'F7l|' + n for n, d in stripe.disputes.items() if bare(d.get('payment_intent')) == payment}
    entry = next((e['entry_id'] for e in reversed(books.journal) if (payment in str(e.get('idempotency_key')) or str(e.get('idempotency_key')) in disputes) and any(x['account'] in (STRIPE_BALANCE, '1300') and cents(x['credit']) for x in e['lines']) and e.get('memo_code') != 'F13f'), None)
    return CLOSE_THE_BREAK % (waits, waits, entry) if entry else NOT_BOOKED_YET


def nothing_to_do(p):
    """It is paid, and Finance shows it open. As long as something of it waits, or is missing, that is no such row."""
    return p.get('why') == 'PAID_AND_SHOWN_OPEN' and p.get('state', 'shown') == 'shown'


def is_open(report):
    """What still wants a person, in one place: whoever says that nothing is to be done, or that the watch is over, asks here. -> {what: how many}, only what there is."""
    rows = report.get('pages', ())
    out = {'lost': sum(map(stands, rows)), 'held': len({p['invoice'] for p in rows if not nothing_to_do(p)}) + len(report.get('more_held', ())), 'same_work': len(held_by_name(report)), 'twice': len(report.get('surplus', ())), 'look': len(report.get('look_again', ()))}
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
    in a void of one: a void would let the work be ordered and charged anew while the money is on its way. names holds also what stays held after a word ``settled`` (release.stays). numbers: those of lost invoices, never used again (numbers).
    since: names on which something was written since the comparison; they stay held until the next one (release.came_between). turn: how often this list has changed: so it is known which of two is the later one."""
    rows, released = report['pages'], set(report.get('released', ()))
    # who has paid twice has paid: once the one payment is given back Finance opens his invoice again, and until the next comparison nobody else would hold it (round 16, item 22)
    names, everything = {p['invoice'] for p in (*rows, *report.get('surplus', ()))} | set(held_by_name(report)) | set(report.get('more_held', ())) | set(report.get('quiet', ())) | set(report.get('unheard', ())) | set(report.get('since', ())) | {n for n, p in report.get('looked', {}).items() if paid_in_full(p)}, any(map(stands, rows)) or bool(report.get('one_copy') or report.get('look_again') and not report.get('read_once_more'))  # an older copy may lack a payment that was lost since; and after a word ``settled`` Finance is read once more first (release.came_between)
    named = [p for p in rows if not p.get('settled')]
    return {'no_void': sorted({*(p['invoice'] for p in named), *report.get('more_held', ()), *report.get('since', ())}), 'buys': sorted({p['buy'] for p in named if p.get('buy')}), 'names': sorted(names), 'all': everything, 'free': sorted(released - names) if everything else [], 'numbers': list(report.get('numbers', ())), 'turn': report.get('turn', 0)}


def is_held(listed, n):
    return n in listed['names'] or listed['all'] and n not in listed['free']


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
    hand = ONE_ENTRY % (to_1060(total), ITS_NAME)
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
    return {DISPUTED: '1300', PAID_OUT: '1010'}.get(m['what']) or ('5020' if m['type'] in FEES else ANY_ACCOUNT)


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
    """The one entry, whole: both accounts, the sum, and its name (ITS_NAME, which compare puts in)."""
    return BY_HAND % (in_figures(m['cents'], other_side(m, clients)), ITS_NAME)


def in_figures(cents, other):
    side, _, money = to_1060(cents).split()
    return f'{side} 1060 {money} and {"credit" if side == "debit" else "debit"} {other} {money}'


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
    made = sum(f['created'] <= at for f in stripe.refunds.values() if whose_is(f) == whose)
    return books.heard('refund[.].*|charge[.]refund[.].*', {source}, at) or books.heard('charge[.]refunded', names) >= made or books.heard('charge[.]refunded', names, at + CLOCKS)


def unheard(books, stripe, now, payments, missing, ways, theirs, but=()):
    """Does something stand at Stripe about these payments that Finance has not heard? It shows the invoice paid, and opens it at the moment when it hears it: so its name is held until both agree, line by line. By the sums alone a refund that failed and the one
    that was made again hide each other. Nobody has anything to do, and nobody is told. The pair that hides itself can come for as long as Stripe sends an event."""
    if any({m['payment'], m['whose'], bare((stripe.disputes.get(m['whose']) or {}).get('payment_intent'))} & set(payments) for m in (*missing, *(w for w in ways if w['what'] != PAID))):
        return True
    return any(line not in but and now - stripe.lines[line]['created'] < AGAIN and not heard_of(GIVEN_BACK, p, line, moved, books, stripe) for p in payments for line, moved in theirs.get((GIVEN_BACK, p, False), ()))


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
            return {**on_its_way(kind, what, whose, line, moved, moved, state, at), 'by': 'wait', 'fee': fee}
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
        loss = next((e for e in books.journal if e.get('idempotency_key') == 'F7l|' + whose), None)
        took = next((x['account'] for x in loss['lines'] if cents(x['debit'])), None) if loss else None
        m = row_of(stripe, what, whose, fee, line, moved, payment)
        money = to_1060(moved).split()[2]
        if took == '2070' and not fee and sum(cents(x['debit']) for x in loss['lines']) == moved:
            # Finance takes nothing by hand on 2070 but the reversal of an entry. So the loss itself is taken back, and the dispute ends as one that was won at once: the refund then finds the money on 2070. Finance would take the reversal twice
            turned = defaultdict(list)
            for e in books.journal:
                turned[e.get('reverses_entry_id')].append(e)
            return {**m, 'by': 'hand', 'do': LOST_FOR_GOOD + ('' if taken_back(loss, turned) else THE_LOSS_BACK % (loss['entry_id'], money)) + in_two_lines(m, clients)}
        homeless = any((x.get('stripe') or {}).get('payment_intent') == payment and not x.get('invoice_id') for x in books.kept['receipts'].values())
        stays = BOTH_STAY % money if (took == '2070' or not loss and homeless) and not fee else ''
        booked_as = m if fee else {**m, 'fee': True} if took == '5030' else {**m, 'what': FAILED, 'whose': payment}
        return {**m, 'by': 'hand', 'other': other_side(booked_as, clients), 'do': LOST_FOR_GOOD + in_two_lines(booked_as, clients) + stays}
    if what == DISPUTED and state not in CLOSED and not heard and now - at >= AGAIN:
        return {**on_its_way(kind, what, whose, line, moved, moved, state, at, payment), 'by': 'wait', 'fee': fee}
    return advised(row_of(stripe, what, whose, fee, line, moved, payment), event, at, heard, now, clients)
