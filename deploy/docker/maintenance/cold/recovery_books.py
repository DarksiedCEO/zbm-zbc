"""May the services open on these restored books? Finance's journal against Stripe's own list of every movement of money (ADR 0062).

Any number of clients, any order, any age: no event is read, for Stripe forgets those. ``Books`` proves Finance's log and turns it into movements,
``Stripe`` reads the account whole, ``compare`` lays one against the other. What Stripe has and the books lack is listed with what to do about it,
never booked here: that is Finance's work. A disagreement is only this: money in the books that Stripe does not have, or has with another sum.

Each line of Stripe belongs to a thing (a payment, a refund, a dispute, a payout), and the state of the thing is read at Stripe. Only what is final can be
missing; what Finance books later by itself is ON ITS WAY. What is missing, on its way and disagrees explains the whole difference of the two balances, or
there is no report.

Finance books refunds as running totals, one key for each total, in the order in which it hears of them. So what it holds of one payment is compared
with the sums of Stripe's lines about it (``lacks``). Which flow, which account on the other side, which
invoice: that is judged by Finance's own checks when it starts, and not once more here.
"""
from collections import defaultdict
from datetime import datetime
import hashlib
import itertools
import json
import re
import time

STRIPE_BALANCE = '1060'
PAGES, ROWS = 100, 100  # of one list
READ_AGAIN = 3  # money may move while the lists are read
LISTED = 400  # rows of one kind in a report
SUMS = 20000  # that are tried for one entry by hand
AGAIN = 29 * 86400  # seconds; so long Stripe sends an event again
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
# The events of Finance after which it has read this thing at Stripe
HEARD = {PAID: '(payment_intent|charge)[.].*', GIVEN_BACK: 'charge[.]refund.*|refund[.].*', FAILED: 'charge[.]failed|payment_intent[.]payment_failed', DISPUTED: 'charge[.]dispute[.].*'}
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
                elif op == 'journal':
                    self.journal.append(value)
                    self.booked_at[value['entry_id']] = record.get('at')
                elif op == 'reconcile':
                    voids.append((value.get('reconcile_event_id'), value.get('payload') or {}))
            if kind not in OF_A_START:
                self.until = record.get('at')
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

    def heard(self, what, names, since, paid_out=None):
        """Finance has read this thing at Stripe after that moment, for an event of it."""
        kind = paid_out or HEARD.get(what)
        return bool(kind) and any(r.get('object_id') in names and re.fullmatch(kind, str(r.get('type'))) and seconds(r.get('at')) >= since - 60 for r in self.kept['stripe_events'].values())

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
            self.charges, self.refunds, self.disputes, self.payouts = (self.whole('/v1/' + x) for x in ('charges', 'refunds', 'disputes', 'payouts'))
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
            raise Refused('Stripe was not read')
        return kind == 'ok'

    def get(self, path, query=()):
        kind, status, value = self.call('GET', path, query=list(query))
        if kind != 'ok' or type(value) is not dict:
            exc = Refused('Stripe does not let this key read') if status in (401, 403) else Refused('Stripe was not read')
            exc.names = [f'{path.removeprefix("/v1/").replace("_", " ")} {status}']
            raise exc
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
    return {'type': kind, 'what': what, 'whose': whose, 'id': name, 'payment': payment, 'cents': cents, 'differs': differs, 'state': state, 'at': at, 'do': 'wait, and book nothing. Finance books it by itself when Stripe says how it ended'}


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


def compare(books, stripe, account, live, now, accepted=None):
    """The report; or Refused. ``accepted``: the digest of the disagreements that Andre opens on, or SHOW."""
    (totals, exact, by_hand), theirs = books.movements(), stripe.movements()
    missing, disagree, ways, loose = [], [], [], defaultdict(list)
    for f in stripe.refunds.values():
        if not f.get('balance_transaction'):
            loose[bare(f.get('payment_intent')) or bare(f.get('charge'))].append(f)
    for key in sorted({*theirs, *totals, *((GIVEN_BACK, whose, False) for whose in loose)}):
        what, whose, fee = key
        rows, total, these = theirs.get(key, []), totals.get(key, 0), loose[whose] if what == GIVEN_BACK and not fee else []
        rest = [row for row in rows if exact.get((row[0], fee)) != row[1] or exact.pop((row[0], fee)) is None]
        gone, have = refunds_of(rest, total, these)
        if gone is None:
            disagree.append({'why': 'OTHER_SUM' if rows else 'NOT_AT_STRIPE', 'what': what, 'whose': whose, 'fee': fee, 'cents': sum(c for _, c in rest), 'booked_cents': total})
        for line, moved in gone or ():
            m = told(key, line, moved, books, stripe, now)
            (missing if m['by'] != 'wait' else ways).append(m)
        for f in these:
            if f in have and f['status'] in NEVER:  # Finance took it off at once, and Stripe never did
                missing.append(advised({'type': 'refund that failed before it was paid', 'what': what, 'whose': whose, 'fee': False, 'id': f['id'], 'source': f['id'], 'payment': whose, 'cents': f['amount'], 'at': f['created']},
                                       'refund.failed', f['created'], books.heard(what, {f['id']}, f['created'], 'refund[.]failed'), now))
            elif f in have or f['status'] in ('pending', 'requires_action'):
                ways.append(on_its_way('refund', what, whose, f['id'], -f['amount'], f['amount'] if f in have else 0, f['status'], f['created'], whose))
    disagree += [{'why': 'OTHER_SUM' if line in stripe.lines else 'NOT_AT_STRIPE', 'what': 'line', 'whose': line, 'fee': fee, 'cents': 0, 'booked_cents': moved} for (line, fee), moved in sorted(exact.items())]
    place = {line: n for n, line in enumerate(stripe.lines)}
    missing.sort(key=lambda m: (m['at'], place.get(m['id'], len(place)), m['fee']))  # as it happened
    older, missing = earlier(missing, seconds(books.since))
    came_and_went = []  # nobody can book it any more, and nothing of it is left: Finance books no payment that has failed
    for whose in sorted({m['whose'] for m in missing if m['what'] == FAILED}):
        both = [m for m in missing if m['whose'] == whose and m['what'] in (PAID, FAILED) and not m['fee']]
        if sum(m['cents'] for m in both) == 0:
            came_and_went += both
            missing = [m for m in missing if m not in both]
    hand, nothing = match(by_hand, missing, [w for w in ways if w['differs'] == w['cents']])
    for d in hand:
        coming = [w for w in d.pop('lines') if w in ways]
        for w in coming:  # it is in the books by hand, and Finance will book it once more
            w['differs'] = 0
            if w is coming[0]:
                missing.append({'type': 'by hand, and on its way', 'what': w['what'], 'whose': w['whose'], 'fee': False, 'id': d['entries'][0], 'source': None, 'payment': w['payment'], 'cents': 0, 'at': w['at'], 'by': 'hand',
                                'do': f'take the entry {d["entries"][0]} back by a correction that reverses it: {w["id"]} is on its way, and Finance books it by itself when it arrives. Then recovery check'})
        d.pop('of')
    missing.sort(key=lambda m: (m['at'], place.get(m['id'], len(place)), m['fee']))
    disagree += [{'why': 'NOT_AT_STRIPE', 'what': 'by hand', 'whose': n['entries'][0], 'fee': False, 'cents': 0, 'booked_cents': n['cents']} for n in nothing]
    known, states = books.kept['stripe_disputes'], []
    for d in stripe.disputes.values():
        if (known.get(d['id']) or {}).get('status') != d['status'] and not any(m['whose'] == d['id'] for m in (*missing, *ways)):  # it moved without money
            # Stripe can still send what happened since the backup; what is older is only told, or the hold would never end
            (missing if now - seconds(books.until) < AGAIN and d['created'] >= seconds(books.since) else states).append(
                {'type': 'dispute', 'what': DISPUTED, 'whose': d['id'], 'fee': False, 'id': d['id'], 'source': None, 'payment': bare(d.get('payment_intent')), 'cents': 0, 'state': d['status'], 'at': d['created'], 'by': 'event',
                 'do': f'have Stripe send the newest charge.dispute event of {d["id"]} again (Dashboard, Developers, Events), then recovery check'})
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
              'not_known_here': f'decisions made after {books.until} (a hold, a stop, an acceptance, an invoice, an approval) are at no provider. Money that came by bank after it is not at Stripe either: '
                                'look at the statement of the bank before anybody is asked to pay, and enter its lines again'}
    if disagree and accepted not in (SHOW, digest(disagree)):
        exc = Refused('books and Stripe disagree')
        exc.report, exc.accept = report, digest(disagree)
        raise exc
    return report


def seconds(at):
    return datetime.fromisoformat(at.replace('Z', '+00:00')).timestamp() if at else 0


def booked(books):
    return sum(cents(line['debit']) - cents(line['credit']) for e in books.journal if e['entity'] == 'zbm' for line in e['lines'] if line['account'] == STRIPE_BALANCE)


def yes_to(report):
    """What a yes names: what is missing, what disagrees, and from when on nobody knows. The same as long as these are the same, however often it is compared."""
    return digest({k: report[k] for k in ('account', 'mode', 'books_until', 'missing', 'disagree')})


def earlier(missing, since):
    """What moved at Stripe before Finance wrote its first line, of an earlier business on the same account. Finance never hears of it: it is ONE thing that is missing, and one entry by hand ends it. If nothing of it is
    left at Stripe, nothing is missing. -> (what the report says of it, or None; what is missing)."""
    old = [m for m in missing if m['at'] < since]
    if not old:
        return None, missing
    total, name = sum(m['cents'] for m in old), digest([(m['id'], m['cents']) for m in old])
    hand = f'one entry by hand for all of them: a correction, {"debit" if total > 0 else "credit"} 1060 {abs(total) // 100}.{abs(total) % 100:02d}, then recovery check'
    says = {'lines': len(old), 'cents': total, 'from': min(m['at'] for m in old), 'to': max(m['at'] for m in old), 'sha256': name, 'some_of_them': [{k: m[k] for k in ('type', 'id', 'cents', 'at')} for m in old[:20]],
            'what': 'these lines are older than the first line of the log of Finance'}
    one = {'type': 'older than Finance', 'what': OTHER, 'whose': None, 'fee': False, 'id': 'older-' + name[:16], 'source': None, 'payment': None, 'cents': total, 'at': says['to'], 'by': 'hand', 'do': f'{len(old)} lines are older than Finance itself: {hand}'}
    return says, ([one] if total else []) + [m for m in missing if m['at'] >= since]


def advised(m, event, at, heard, now):
    """What Andre can do about it, and only one way at a time: its event, as long as Stripe can send it and Finance has not heard it; by hand only after that. at: when the event was."""
    cents = m['cents']
    if event and not heard and now - at < AGAIN:
        return {**m, 'by': 'event', 'do': f'have Stripe send {event} of {m["whose"]} again (Dashboard, Developers, Events), then recovery check. Book nothing by hand: Finance books it when the event comes'}
    why = 'Finance has heard of it and does not book it by itself' if heard else 'no event brings it any more'
    return {**m, 'by': 'hand', 'do': f'{why}: book it by a correction, {"debit" if cents > 0 else "credit"} 1060 {abs(cents) // 100}.{abs(cents) % 100:02d}, then recovery check'}


def told(key, line, moved, books, stripe, now):
    """One line that the books lack, as Andre has to find it at Stripe: ``by`` 'event' or 'hand', and what to do. Or 'wait': the thing is on its way (on_its_way)."""
    what, whose, fee = key
    t = stripe.lines[line]
    source, at = bare(t.get('source')), t['created']
    payment = whose if what in (PAID, GIVEN_BACK, FAILED) else bare((stripe.disputes.get(whose) or {}).get('payment_intent'))
    kind = 'fee of ' + t['type'] if fee else t['type']
    event = {PAID: 'payment_intent.succeeded', GIVEN_BACK: 'charge.refunded' if moved < 0 else 'refund.failed', FAILED: 'charge.failed', DISPUTED: 'the newest charge.dispute'}.get(what)
    names, heard_as, state = {whose, source}, None, None
    if what == PAID_OUT:
        po = stripe.payouts[whose]
        state, out = po['status'], [x['amount'] for x in stripe.lines.values() if bare(x.get('source')) == whose]
        if state in UNDER_WAY or state in NEVER and out == [moved]:  # it leaves when it is made and is booked when it arrives; or it has failed and is not back yet
            return {**on_its_way(kind, what, whose, line, moved, moved, state, at), 'by': 'wait'}
        event = heard_as = 'payout.paid' if moved < 0 else 'payout.failed' if state == 'failed' else None  # Finance books no payout below zero, and none that was cancelled after the bank had shown it
        if type(po.get('arrival_date')) is int:
            at = max(at, min(po['arrival_date'], now))
    elif what == DISPUTED:
        state = stripe.disputes[whose]['status']
    else:
        names |= {c['id'] for c in stripe.charges.values() if bare(c.get('payment_intent')) == whose} | {f['id'] for f in stripe.refunds.values() if bare(f.get('payment_intent')) == whose}
    heard = books.heard(what, names, t['created'], heard_as)
    if what == DISPUTED and state not in CLOSED and not heard and now - at >= AGAIN:
        return {**on_its_way(kind, what, whose, line, moved, moved, state, at, payment), 'by': 'wait'}
    return advised({'type': kind, 'what': what, 'whose': whose, 'fee': fee, 'id': line, 'source': source, 'payment': payment, 'cents': moved, 'at': t['created']}, event, at, heard, now)
