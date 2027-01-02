"""Whose money is it? Round 17, item 9, version 3: one invoice, one sum. The program holds the invoice and says the numbers; it advises only in the few states whose way was walked to its end, and it is silent only where all agrees.

Random histories of one invoice in the unit world of test_recovery_books, and the named cases below. It is paid by page, by debit and by bank, given back in full and in part, the refund stands or fails, he disputes, the bank decides either way and
gives the money back at once or later, Andre closes a break early or late, Compliance refuses the client; some of it before the loss, some after it, heard by Finance or not.

The oracle (Life.here, undecided, wants) keeps its own account of what happened, and never looks into recovery_books. What Finance writes down of each thing is worked out here from services/finance-py/src/svc_stripe.py and svc_books.py, as a
stand-in; the walks with the real Finance are in test_every_day_of_a_business."""
import copy
import pathlib
import random
import re
import tempfile
import unittest
import unittest.mock
from types import SimpleNamespace as NS

import _runtime_path  # noqa: F401
import after_recovery
import owner_wire
import recovery_books as r
import recovery_controller
import release
from test_recovery_books import Company

ONE, DUE = 'fin-inv-' + 'A' * 26, 150000
HISTORIES = 1500
OFTEN = {'Andre closes too early': .3, 'Andre closes': 6, 'Andre closes the others': 3, 'the money of the won comes': 2, 'an unknown page ends': 2, 'refund fails': 3, 'won': 3, 'lost': 2, 'settles': 2, 'refund': 2, 'bank': 2, 'Compliance refuses': .3}  # what ends something, or turns it round, is where the faults were
BACK = re.compile(r'[Gg]ive (?:him )?back (?:exactly )?(\d+)[.](\d\d) USD of (pi_\w+)')
ALL_BACK = re.compile(r'give the money back to him once more')
D0 = 'LOOK_AT_IT'
NOT_NOW = 'nothing is to be given back'  # is said where all is decided and in the books


class Life(Company):
    """What happened, for the oracle; the account at Stripe; and what Finance has written of it, if it heard."""

    def __init__(self, media=False):
        super().__init__(1)  # another client, who has paid once and of whom nothing is ever said
        self.unbooked = {}
        self.media, self.paid, self.bank, self.blocked, self.heard, self.said = media, {}, [], False, True, []
        self.inv = {'status': 'issued', 'client_id': 'acme', 'total': '1500.00', **({'media_buy_id': 'fin-buy-1', 'kind': 'media_prepayment'} if media else {})}
        self.rcts, self.brks, self.unknown, self.other, self.behind, self.before, self.written, self.keys, self.on_2070 = {}, {}, 0, 0, False, None, set(), set(), set()
        self.buy = {'buy_id': 'fin-buy-1', 'status': 'awaiting_payment', 'vendor_paid': '0.00'} if media else None
        self.put('invoices', ONE, **self.inv)

    # ---- the oracle
    @property
    def behind(self):
        """Is a line of Stripe missing in the books?"""
        return self.not_heard or any(self.unbooked.values())

    @behind.setter
    def behind(self, value):
        self.not_heard = value

    def here(self, name):
        p = self.paid[name]
        return (DUE if p['arrived'] else 0) - sum(c for c, how in p['refunds'] if how == 'stands') - sum(c for c, how in p['disputes'] if how in ('open', 'lost', 'won, not here'))

    def sum(self):
        return sum(map(self.here, self.paid)) + self.by_bank()

    def by_bank(self):
        return DUE * sum(self.bank) + self.other

    def undecided(self):
        return bool(self.waits())

    def waits(self):
        """Only what is lost is final: what was won and has not come back can still come."""
        return [w for w, how in (('a debit', any(p['under_way'] for p in self.paid.values())), ('a refund', any(h == 'under way' for p in self.paid.values() for _, h in p['refunds'])),
                                 ('a dispute', any(h == 'open' for p in self.paid.values() for _, h in p['disputes'])), ('what was won', any(h == 'won, not here' for p in self.paid.values() for _, h in p['disputes'])), ('a page', self.unknown)) if how]

    def finance(self):
        return self.inv['status'] if self.heard else self.known

    def by_finance(self):
        """What Finance's own receipts say of this invoice."""
        return sum(DUE - sum(round(100 * float((x.get('stripe') or {}).get(k) or 0)) for k in ('refunded', 'charged_back')) for x in self.rcts.values() if x.get('invoice_id') == ONE and x['status'] != 'returned')

    def open_breaks(self):
        """Those of Finance on this invoice and its payments. It opens one for every refund (svc_stripe.py): as long as its own number for this receipt is that of the refunds that stand, that is no news."""
        def agrees(b):
            name = b['receipt_id'][4:]
            return b['leg'] == 'stripe_refund' and round(100 * float(self.rcts[b['receipt_id']]['stripe'].get('refunded') or 0)) == sum(c for c, how in self.paid[name]['refunds'] if how == 'stands')
        return sorted(n for n, b in self.brks.items() if b['status'] == 'open' and ('breaks', n) in self.written and not agrees(b))

    def wants(self):
        """The table of version 3, from what happened. -> what the program has to do with this invoice."""
        here, shows, its = self.sum(), self.finance(), [n for n in self.paid if self.here(n)]
        opens = self.open_breaks()
        back = [n for n in opens if self.brks[n]['leg'] == 'unapplied_cash' and self.brks[n]['receipt_id'][4:] in self.paid and not self.here(self.brks[n]['receipt_id'][4:])]
        if self.blocked:
            return 'blocked'
        if self.undecided():
            return 'wait'
        if self.behind:
            return 'missing'
        if here == 0 and shows == 'issued':
            return 'free'
        if here == DUE and shows == 'issued' and not self.media and len(its) == 1 and self.here(its[0]) == DUE and set(opens) <= {'brk_' + its[0]}:
            return 'shown open'
        more = [n for n in its if self.rcts['rct_' + n].get('invoice_id') != ONE]
        over = [n for n in its if n in more or self.rcts['rct_' + n].get('status') in ('refunded', 'charged_back')]  # Finance has no place for it, or has taken it off: if all of that is more than what is too much, nobody can say which one goes back
        sure = sum(map(self.here, over)) <= max(0, here - DUE)
        if sure and self.by_finance() == DUE and here == 2 * DUE and shows == 'paid' and not self.media and not self.other and len(more) == 1 and self.here(more[0]) == DUE and all(self.here(n) == DUE for n in its) and not self.paid[more[0]]['disputes'] and not self.paid[more[0]]['refunds'] and opens == ['brk_' + more[0]]:
            return 'twice'  # and this one can be given back at Stripe
        if shows == 'paid' and here == self.by_finance() <= DUE and not (self.media and (self.buy.get('payment_refunded') or self.buy.get('payment_disputed'))):
            return 'silent' if not opens else 'close' if opens == back and sure else D0
        return D0

    # ---- what Finance writes
    def writes(self, coll, table, key, **new):
        table[key] = {**table.get(key, {}), **new}
        if self.heard:
            self.put(coll, key, **table[key])
            self.written.add((coll, key))
        else:
            self.behind = True

    def invoice(self, **new):
        self.inv.update(new)
        if self.heard:
            self.put('invoices', ONE, **self.inv)

    def moves(self, key, cents, other='1100'):
        if self.heard and key not in self.keys:
            self.keys.add(key)
            self.book(key, cents, other)
        elif self.heard:  # refunded to the same total for the second time, which Finance takes for the same posting; if that one fails too, nothing is missing any more
            self.unbooked[key.split('|')[1]] = self.unbooked.get(key.split('|')[1], 0) + cents
        else:
            self.behind = True

    def refunded(self, prefix, name, cents):
        self.moves('%s|pi_%s|%.2f' % (prefix, name, self.given(name) / 100), cents)

    def opens(self, key, leg, name, **more):
        self.writes('breaks', self.brks, key, leg=leg, status='open', receipt_id='rct_' + name, opened_at=self.when(), **more)

    def when(self):
        return r.datetime.fromtimestamp(self.at).astimezone().isoformat()

    def flags(self, **more):
        if self.buy:
            self.buy.update(more)
            if self.heard:
                self.put('media_buys', 'fin-buy-1', **self.buy)

    def held(self, name):
        return {'kind': 'refused', 'sanctions': True, 'sanctions_ground': 'sdn', 'receipt_id': 'rct_' + name, 'break_id': 'brk_c_' + name}

    def comes(self, name):
        """The money of a payment is here. Finance books it to the invoice if that is open, else to nobody, with a break."""
        fits = self.inv['status'] == 'issued'
        self.moves('F13|pi_' + name, DUE, '1100' if fits else '2070')
        self.moves('F13f|pi_' + name, -500, '5020')
        self.writes('receipts', self.rcts, 'rct_' + name, receipt_id='rct_' + name, amount='1500.00', invoice_id=ONE if fits else None, status='matched' if fits else 'unapplied', stripe={'payment_intent': 'pi_' + name}, **({'held_compliance': self.held(name)} if self.blocked and not fits else {}))
        if fits:
            self.invoice(status='paid', **({'held_compliance': self.held(name)} if self.blocked else {}))
        else:
            self.writes('breaks', self.brks, 'brk_' + name, leg='unapplied_cash', status='open', receipt_id='rct_' + name, opened_at='2026-10-02T00:00:00Z')
        if self.media and fits:
            self.flags(status='prepaid', payment_refunded=False)
        if self.blocked:
            self.writes('breaks', self.brks, 'brk_c_' + name, leg='compliance_hold', status='open', receipt_id='rct_' + name, note='payment from a client refused on SANCTIONS grounds: do not refund or move it')

    # ---- what can happen next
    def possible(self):
        out, p = [], self.paid
        if len(p) + len(self.bank) < 4:
            if self.inv['status'] == 'issued' and (self.sum() == 0 or self.heard) and not self.blocked and not self.unknown:
                out += [] if self.media else ['page']
                out += ['debit']
            out += ['bank', 'a part by bank'] if self.inv['status'] == 'issued' and self.heard else []
            out += ['an unknown page'] if not self.unknown and not self.heard else []
        for n, v in p.items():
            out += [('settles', n), ('bounces', n)] if v['under_way'] else []
            if v['arrived'] and self.here(n) > 0 and not any(h == 'open' for _, h in v['disputes']) and not any(h == 'under way' for _, h in v['refunds']):
                out += [('refund', n), ('refund a part', n), ('refund under way', n)] + ([('dispute', n), ('dispute a part', n)] if not v['disputes'] else [])
            out += [('refund fails', n)] * any(h in ('stands', 'under way') for _, h in v['refunds'])
            out += [('lost', n), ('won', n)] if any(h == 'open' for _, h in v['disputes']) else [('won', n)] if any(h == 'lost' for _, h in v['disputes']) else [('the money of the won comes', n)] if any(h == 'won, not here' for _, h in v['disputes']) else []
            out += [('won, not here', n)] if any(h == 'open' for _, h in v['disputes']) else []
            out += [('Andre closes', n)] if self.brks.get('brk_' + n, {}).get('status') == 'open' and v['entry'] and self.heard else []  # with the entry of a refund, as he is told; perhaps with a text of yesterday
        out += [('Andre closes too early', n) for n in p if self.heard and self.here(n) > 0 and self.brks.get('brk_' + n, {}).get('status') == 'open']  # Finance takes any entry that was posted after the break was opened
        out += ['Andre closes the others'] * (self.heard and any(b['status'] == 'open' and b['leg'] not in ('unapplied_cash', 'compliance_hold') for b in self.brks.values())) + ['an unknown page ends'] * bool(self.unknown)
        out += ['bank takes back'] * bool(any(self.bank) and self.heard and not self.blocked) + ['Compliance refuses'] * (not self.blocked and self.heard and (any(self.bank) or any(self.here(n) > 0 and 'rct_' + n in self.rcts for n in p)))  # of a client without money here nothing stands in Finance; it asks Compliance itself before it makes a page
        return out

    def does(self, what):
        what, name = what if type(what) is tuple else (what, None)
        self.at += 60
        self.said.append((what, name, 'heard' if self.heard else 'not heard'))
        p = self.paid.get(name)
        rct = self.rcts.get('rct_' + name, {}) if name else {}
        fits = rct.get('invoice_id') == ONE
        matched = rct.get('status') in ('matched', 'partially_refunded') and rct.get('invoice_id') == ONE
        if what in ('page', 'debit'):
            name = 'p%d' % len(self.paid)
            self.paid[name] = {'arrived': what == 'page', 'under_way': what == 'debit', 'refunds': [], 'disputes': [], 're': [], 'entry': None}
            self.sessions['cs_' + name] = {'id': 'cs_' + name, 'client_reference_id': ONE, 'status': 'complete', 'payment_intent': 'pi_' + name, 'amount_total': DUE, 'created': self.at, 'expires_at': self.at + 86400}
            self.marks['pi_' + name] = ONE
            self.writes('stripe_sessions', {}, 'cs_' + name, invoice_id=ONE, status='open')
            if what == 'page':
                self.pay(name, DUE, book=False)
                self.comes(name)
            else:
                self.charges['ch_' + name] = {'id': 'ch_' + name, 'payment_intent': 'pi_' + name, 'amount': DUE, 'status': 'pending', 'balance_transaction': None, 'failure_balance_transaction': None, 'livemode': False, 'created': self.at}
        elif what in ('settles', 'bounces'):
            p.update(under_way=False, arrived=what == 'settles')
            if what == 'settles':
                self.pay(name, DUE, book=False)
                self.comes(name)
            else:
                self.charges['ch_' + name]['status'] = 'failed'
        elif what == 'bank':
            self.bank.append(1)
            n = 'rct_b%d' % len(self.bank)
            self.book('F11a|' + n, DUE, mine='1010')
            self.writes('receipts', self.rcts, n, receipt_id=n, amount='1500.00', invoice_id=ONE, status='matched', entry_id='je-%d' % self.n, reference_token=ONE)
            self.invoice(status='paid')
            self.flags(status='prepaid', payment_refunded=False)
        elif what == 'a part by bank':  # Finance matches only the whole sum: it names this invoice, and is booked to nobody
            self.other += 50000
            n = 'rct_t%d' % self.other
            self.book('F1u|' + n, 50000, '2070', mine='1010')
            self.writes('receipts', self.rcts, n, receipt_id=n, amount='500.00', invoice_id=None, status='unapplied', entry_id='je-%d' % self.n, reference_token=ONE)
            self.opens('brk_t%d' % self.other, 'unapplied_cash', n[4:])
        elif what == 'bank takes back':
            n = self.bank.index(1)
            self.bank[n] = 0
            n = 'rct_b%d' % (n + 1)
            self.book('corr|' + n, -DUE, memo='F11a', reverses=self.rcts[n]['entry_id'], mine='1010')
            if self.media:
                self.writes('receipts', self.rcts, n, status='returned')
                self.invoice(status='issued')
                self.flags(status='payment_returned', payment_returned=True)
            # of a service Finance takes back no receipt: only Andre's entry says it, and the invoice stays paid (svc_books.py: receipts/{id}/return)
        elif what == 'an unknown page':
            self.unknown = 1
            self.sessions['cs_u%d' % len(self.sessions)] = {'id': 'cs_u%d' % len(self.sessions), 'client_reference_id': ONE, 'status': 'open', 'payment_intent': None, 'amount_total': DUE, 'created': self.at, 'expires_at': self.at + 86400}
        elif what == 'an unknown page ends':
            self.unknown = 0
            next(v for v in self.sessions.values() if v['status'] == 'open')['status'] = 'expired'
        elif what in ('refund', 'refund a part', 'refund under way'):
            cents = self.here(name) if what != 'refund a part' else max(100, self.here(name) // 3)
            rid = self.refund(name, cents, book=False)
            p['refunds'].append((cents, 'under way' if what == 'refund under way' else 'stands'))
            p['re'].append(rid)
            if what == 'refund under way':
                self.refunds[rid]['status'] = 'pending'
            self.refunded('F7r', name, -cents)
            if self.heard:
                p.update(entry='je-%d' % self.n, entry_of=len(p['refunds']) - 1)
            self.charges['ch_' + name]['amount_refunded'] = self.given(name)
            self.given_back(name, rct, matched)
            self.hears_of('charge.refunded', 'ch_' + name)
            self.opens('brk_f_%s_%d' % (name, len(p['refunds'])), 'stripe_refund', name)
        elif what == 'refund fails':
            n = next(n for n in reversed(range(len(p['refunds']))) if p['refunds'][n][1] in ('stands', 'under way'))
            cents, rid = p['refunds'][n][0], p['re'][n]
            p['refunds'][n] = (cents, 'failed')
            self.charges['ch_' + name]['amount_refunded'] = self.given(name)
            self.refunds[rid].update(status='failed', failure_balance_transaction=self.txn(cents, 0, rid, 'refund_failure'))
            self.refunded('F7rr', name, cents)
            self.hears_of('refund.failed', rid)
            if rct.get('status') in ('refunded', 'partially_refunded', 'unapplied') and not self.media:
                back = self.given(name)
                self.writes('receipts', self.rcts, 'rct_' + name, status='unapplied' if not rct.get('invoice_id') else 'partially_refunded' if back else 'matched', stripe={**rct['stripe'], 'refunded': '%.2f' % (back / 100)})
                if rct.get('invoice_id') and self.inv['status'] == 'issued':
                    self.invoice(status='paid')
            self.opens('brk_r_%s_%d' % (name, n), 'stripe_refund_reversed', name)
        elif what in ('dispute', 'dispute a part'):
            cents = self.here(name) if what == 'dispute' else max(100, self.here(name) // 2)
            p['disputes'].append((cents, 'open'))
            self.dispute(name, cents, book=False)
            self.charges['ch_' + name]['disputed'] = True
            tid = self.disputes['du_' + name]['balance_transactions'][0]['id']
            self.moves('F7|' + tid, -cents, '1300')
            self.moves('F7f|' + tid, -1500, '5030')
            self.writes('stripe_disputes', {}, 'du_' + name, status='needs_response', finalized=False)
            self.flags(**({'payment_disputed': True} if fits else {}))
        elif what in ('lost', 'won', 'won, not here', 'the money of the won comes'):
            cents, before = p['disputes'][-1]
            how = 'won' if what == 'the money of the won comes' else what
            p['disputes'][-1] = (cents, how)
            d = self.disputes['du_' + name]
            d['status'] = 'lost' if how == 'lost' else 'won'
            if how == 'won':
                tid = self.txn(cents, -1500, 'du_' + name, 'adjustment')
                d['balance_transactions'].append(self.txns[tid])
                self.moves(('corr|' if before == 'lost' else 'F7a|') + tid, cents, '1100 client:acme' if before == 'lost' and ('F7l|du_' + name) not in self.on_2070 else '1300')
                self.moves((f'corr|{tid}-fee' if before == 'lost' else 'F7af|' + tid), 1500, '5030')
            if before != 'lost':  # what is lost is final for Finance
                self.writes('stripe_disputes', {}, 'du_' + name, status=d['status'], finalized=how != 'won, not here')
                if what == 'lost':
                    if self.heard:
                        self.book('F7l|du_' + name, -cents, '1100' if matched else '2070', mine='1300')
                        self.on_2070 |= set() if matched else {'F7l|du_' + name}  # a correction takes it back to 1300 first (LOST_FOR_GOOD)
                    self.writes('receipts', self.rcts, 'rct_' + name, stripe={**rct.get('stripe', {}), 'charged_back': '%.2f' % (cents / 100)})
                    if matched and cents + self.given(name) == DUE:
                        self.writes('receipts', self.rcts, 'rct_' + name, status='charged_back')
                        self.invoice(status='issued', charged_back='%.2f' % (cents / 100))
                        self.flags(status='payment_returned', payment_returned=True)
                    elif matched:
                        self.invoice(charged_back='%.2f' % (cents / 100))  # svc_stripe.py writes it on the invoice too, and it stays there whatever pays the invoice later
                        self.opens('brk_d_' + name, 'dispute_receivable', name)
                elif matched and how == 'won':
                    self.flags(payment_disputed=False)
        elif what == 'Andre closes too early':
            self.writes('breaks', self.brks, 'brk_' + name, status='resolved', explanation_code='misapplied_receipt', resolution={'entry_id': 'je-1', 'at': self.when()})
        elif what == 'Andre closes the others':
            for n, b in self.brks.items():
                if b['status'] == 'open' and b['leg'] not in ('unapplied_cash', 'compliance_hold'):
                    self.writes('breaks', self.brks, n, status='resolved', resolution={'at': self.when()})
        elif what == 'Andre closes':
            p['closed'] = p.get('entry_of')  # None: by a dispute that was lost
            self.writes('breaks', self.brks, 'brk_' + name, status='resolved', explanation_code='misapplied_receipt', resolution={'entry_id': p['entry'], 'at': r.datetime.fromtimestamp(self.at).astimezone().isoformat()})
        elif what == 'Compliance refuses':
            self.blocked = True
            for n in self.paid:
                if self.here(n) > 0 and 'rct_' + n in self.rcts:
                    if self.rcts['rct_' + n].get('invoice_id'):
                        self.invoice(held_compliance=self.held(n))
                    else:
                        self.writes('receipts', self.rcts, 'rct_' + n, held_compliance=self.held(n))
                    self.writes('breaks', self.brks, 'brk_c_' + n, leg='compliance_hold', status='open', receipt_id='rct_' + n, note='SANCTIONS')
            if any(self.bank):
                self.invoice(held_compliance=self.held('b1'))

    def hears_of(self, kind, thing):
        if self.heard:
            self.events_heard = getattr(self, 'events_heard', 0) + 1
            self.put('stripe_events', 'evt_h%d' % self.events_heard, type=kind, object_id=thing, status='handled', at=self.when())

    def given(self, name):
        return sum(c for c, how in self.paid.get(name, {}).get('refunds', ()) if how in ('stands', 'under way'))

    def given_back(self, name, rct, matched):
        back, lost = self.given(name), sum(c for c, how in self.paid[name]['disputes'] if how == 'lost')
        if rct.get('status') == 'charged_back' or not rct:
            return
        whole = back == DUE or matched and lost and back + lost == DUE
        self.writes('receipts', self.rcts, 'rct_' + name, status=('charged_back' if lost and back != DUE else 'refunded') if whole else 'partially_refunded' if matched else 'unapplied', stripe={**rct['stripe'], 'refunded': '%.2f' % (back / 100)})
        if matched:
            self.flags(payment_refunded=True)
        if matched and whole and self.inv['status'] == 'paid':
            self.invoice(status='issued')
            self.flags(status='awaiting_payment')


def advice(got):
    """What a person is told to give back: {payment: cents}. None as cents: all that is left of it."""
    out = {}
    for row in (*got['pages'], *got['surplus']):
        for a, b, payment in BACK.findall(row['do']):
            out[payment] = int(a) * 100 + int(b)
        if ALL_BACK.search(row['do']):
            out[row['payment']] = None
    return out


def state(x):
    """For the kind: what is wanted, and by which facts."""
    here, wants = x.sum(), x.wants()
    by = [p['refunds'][p['closed']][1] for p in x.paid.values() if p.get('closed') is not None]
    return ', '.join([wants + (' for ' + ' and '.join(x.waits()) if wants == 'wait' else ''), 'nothing here' if here == 0 else 'all here' if here == DUE else 'part here' if here < DUE else 'too much here', *(['media'] if x.media else []), 'Finance shows it ' + x.finance(),
                      *(['a break is closed by a refund that ' + ('failed' if 'failed' in by else 'is under way' if 'under way' in by else 'stands')] if by else [])])


def look(x):
    return r.compare(x.books(), x.stripe(), 'acct_x', False, x.at + 60, r.SHOW, (x.before or {}).get('pages', ()), False, x.before)


def broken(x, follow=True):
    """The rules, for one moment of one life. -> [(rule and kind, why)]"""
    x.before = got = look(x)
    door, here, bad, wants, shows = r.door(got), x.sum(), [], x.wants(), x.finance()
    rows, told = [p for p in (*got['pages'], *got['surplus']) if p['invoice'] == ONE], {n: x.here(n[3:]) if c is None else c for n, c in advice(got).items()}
    page, said = shows == 'issued' and ONE not in door['names'] and not door['all'], state(x)
    # the ordinary debit: one payment by a page that Finance knows, and nothing else of the invoice is here or can come. Nobody is told; and nobody gets a second page, which the real Finance would make
    alive = [n for n, p in x.paid.items() if p['under_way'] or x.here(n)]
    only_known = wants in ('wait', 'missing') and set(x.waits()) <= {'a debit'} and not x.by_bank() and len(alive) == 1 and ('receipts', 'rct_' + alive[0]) not in x.written and ('stripe_sessions', 'cs_' + alive[0]) in x.written and shows == 'issued'

    def no(rule, why):
        bad.append((rule + ': ' + said, '%s; %d of %d is here' % (why, here, DUE)))
    if page and wants != 'free' and not (wants == 'missing' and here == 0):  # a debit that has bounced, and Finance has not heard it
        no('1 a page', 'a page')
    if ONE in got['quiet'] and not only_known:
        no('3 it is held without a word', 'and is no ordinary debit')
    if only_known and not any(x.unbooked.values()) and (rows or r.is_open(got)):  # a line that Finance will never book is missing: then it may be named
        no('3 not silent', 'an ordinary debit is named')
    if wants == 'free' and (not page or rows):
        no('1 no page', 'he gets no page, or stays named')
    may = {n: 0 for n in told}
    if wants == 'twice':
        may = {'pi_' + n: DUE for n in x.paid if x.here(n) and x.rcts['rct_' + n].get('invoice_id') != ONE}
    if wants == 'missing':
        may = {n: x.here(n[3:]) if any('If its line under missing does not end it' in p['do'] for p in rows) else 0 for n in told}
        if any(NOT_NOW in p['do'] for p in rows):
            no('3 nothing is to be done', 'it is said that nothing is to be done, and a line is missing')
    if wants == 'twice' and told != may or any(c > may.get(n, 0) for n, c in told.items()):
        no('2 told to give back', 'told to give back %s, and may be %s' % (told, may))
    if wants == 'silent' and rows:
        no('3 not silent', 'it is named: ' + rows[0]['do'][:90])
    quiet = not rows and not got['missing'] and not got['disagree'] and not got['on_its_way']
    if quiet and not only_known and (wants in ('shown open', 'twice', 'close') or wants == 'wait' and (shows == 'issued' or here > DUE or 'what was won' in x.waits())):
        no('3 nothing is said', 'nobody is told anything')
    if wants in ('wait', 'missing') and shows == 'issued' and not only_known and (here or x.waits()) and not rows:
        no('3 it is held and nobody is told why', 'no row')
    if wants == D0 or wants == 'blocked' and (shows == 'issued' or here):
        wanted = {'due': DUE, 'stripe': here - x.by_bank(), 'bank': x.by_bank(), 'finance': shows}
        facts = next((p.get('facts') or {} for p in got['pages'] if p['invoice'] == ONE and p['why'] == D0), None)
        if facts is None or {k: facts.get(k) for k in wanted} != wanted or not x.behind and not set(x.open_breaks()) <= set(facts['breaks']):
            no('3 the numbers are not told', '%s, and it says %s' % (wanted, facts if facts else [p['do'][:60] for p in rows] or 'nothing'))
        if not r.is_open(got):
            no('3 it does not count as open', 'whoever asks hears that nothing is to be done')
    if wants == 'close' and not any('Andre closes the break' in p['do'] for p in rows):
        no('3 the step that closes the break is not told', str([p['do'][:60] for p in rows]))
    if door['all']:
        no('4 all others are held', 'the pages of all others are held')
    if follow and x.heard and wants in ('twice', 'close') and not bad:  # what he does is heard, or it is a line of its own under missing
        name = [*told, *('pi_' + x.brks[n]['receipt_id'][4:] for n in x.open_breaks())][0][3:]
        x.does(('refund', name) if wants == 'twice' else ('Andre closes', name))
        bad = [('4 the advice does not end: ' + rule, why) for rule, why in broken(x)] or ([] if x.wants() in ('silent', 'free', 'close') else [('4 the advice does not end: ' + said, x.wants())])
    return bad


def live(steps, media, loss):
    """These steps, as far as each is possible; from the step ``loss`` on Finance hears nothing. -> the life, for the first moment in which a rule is broken."""
    x = Life(media)
    for n, step in enumerate(steps):
        if n == loss:
            x.heard, x.known = False, x.inv['status']
        if step in x.possible():
            x.does(step)
    return x


def history(seed, lengths=(2, 9)):
    """-> (steps, media, loss, for each step what is wanted and what is broken): the steps are chosen as they go."""
    dice = random.Random(seed)
    media, length, after = dice.random() < .25, dice.randint(*lengths), []
    loss, x, steps = dice.choice((99, 99, length - 1, length - 2)), Life(media), []
    for n in range(length):
        if n == loss:
            x.heard, x.known = False, x.inv['status']
        can = x.possible()
        if not can:
            break
        steps.append(dice.choices(can, [OFTEN.get(c if type(c) is str else c[0], 1) for c in can])[0])
        x.does(steps[-1])
        after.append((x.wants() + (', media' if media else '') + ', ' + x.finance(), broken(goes_on(x))))
    return steps, media, loss, after


def goes_on(x):
    """To judge is to follow the advice, too; so that is done to a copy. The report goes on from look to look."""
    y = copy.deepcopy(x)
    x.before = look(x)
    return y


def shortest(steps, media, loss, rule):
    """The same rule broken with as few steps as can be."""
    n = 0
    while n < len(steps):
        less = steps[:n] + steps[n + 1:]
        at = loss - (n < loss) if loss < 99 else loss
        if any(b[0] == rule for b in broken(live(less, media, at))):
            steps, loss, n = less, at, 0
        else:
            n += 1
    return steps, media, loss


class TheNightRun(unittest.TestCase):
    """Round 18, item 16. What 50,000 long histories found: the report says something only if it is so, if everything of the invoice was heard, and if it was walked to its end; else the numbers."""

    def after(self, steps, loss=99):
        x = live(steps, False, loss)
        got = look(x)
        self.assertFalse(broken(x))
        return x, got, [p['why'] for p in got['pages']]

    def test_what_is_not_heard_gives_no_advice(self):
        """Nothing is missing by the sums, and two things that Finance has not heard hide each other."""
        for steps, loss in ((['debit', 'page', ('settles', 'p0'), ('refund', 'p1'), ('refund fails', 'p1')], 3), (['page', ('refund', 'p0'), 'page', ('refund fails', 'p0'), 'Andre closes the others', ('refund', 'p1'), ('refund a part', 'p0'), ('refund fails', 'p0')], 6),
                            (['debit', 'page', ('settles', 'p0'), ('refund', 'p0'), ('refund', 'p1'), ('refund fails', 'p1')], 4)):  # what he had paid twice is back, and its break is open
            x, got, why = self.after(steps, loss)
            self.assertEqual((got['missing'], why, advice(got), got['surplus']), ([], [D0], {}, []), steps)

    def test_an_advice_that_does_not_end(self):
        """He has paid twice, and Finance's own number for the invoice is another one: what is given back leaves a LOOK_AT_IT behind. So it is one from the beginning."""
        for steps in (['debit', 'page', ('dispute a part', 'p1'), ('lost', 'p1'), 'Andre closes the others', ('settles', 'p0'), ('won', 'p1')], ['debit', 'page', ('refund', 'p1'), 'bank', ('refund fails', 'p1'), 'Andre closes the others', 'bank takes back', ('settles', 'p0')]):
            _, got, why = self.after(steps)
            self.assertEqual((why, advice(got)), ([D0], {}), steps)

    def test_money_that_the_bank_took_back_pays_nothing(self):
        """"it is paid" was said of an invoice whose transfer the bank had taken back, for its receipt still says matched."""
        _, got, why = self.after(['page', ('refund', 'p0'), 'bank', 'bank takes back', ('refund fails', 'p0'), ('dispute', 'p0'), ('lost', 'p0'), 'debit'])
        self.assertEqual((why, got['quiet']), ([], [ONE]))
        got = look(live(['page', ('refund', 'p0'), 'a part by bank', 'debit'], False, 99))
        self.assertEqual([p['why'] for p in got['pages']], [r.WAITS_ON])  # a part pays it neither

    def test_what_is_booked_by_hand_was_heard_by_somebody(self):
        """What he had paid twice is given back, Finance has not heard it, and Andre has booked it: the way goes on to the break, and not to a LOOK_AT_IT for a month."""
        x = live(['debit', 'page', ('settles', 'p0'), ('refund', 'p0')], False, 3)
        self.assertEqual(len(look(x)['missing']), 1)
        x.at += 60
        x.book('corr|by-hand', -DUE, '1100 client:acme')
        got = look(x)
        self.assertEqual((got['missing'], got['pages'], [(p['payment'], p['left']) for p in got['surplus']], got['unheard']), ([], [], [('pi_p0', 0)], [ONE]))


class OneSum(unittest.TestCase):
    def test_random_histories(self):
        """Every one is judged after each of its steps. What is broken is told once for each kind, with the shortest history that shows it. Every state of the table is met."""
        found, count, met = {}, {}, {}
        for seed in range(2 * HISTORIES):
            steps, media, loss, after = history(seed, (2, 9) if seed < HISTORIES else (5, 16))
            for n, (kind, bad) in enumerate(after, 1):
                met[kind] = met.get(kind, 0) + 1
                for rule, why in bad:
                    count[rule] = count.get(rule, 0) + 1
                    if count[rule] > 3:  # its shortest is known well enough
                        continue
                    least = shortest(steps[:n], media, loss, rule)
                    path = ' > '.join((s if type(s) is str else ' '.join(s)) + ('' if n < least[2] else ' (not heard)') for n, s in enumerate(least[0]))
                    if rule not in found or len(least[0]) < found[rule][0]:
                        found[rule] = (len(least[0]), path, why, seed)
        said = ['rule %s | %s | %s (seed %d, %d times)' % (rule, *found[rule][1:], count[rule]) for rule in sorted(found)]
        self.assertFalse(said, '%d kinds in %d histories:\n%s\nmet: %s' % (len(said), HISTORIES, '\n'.join(said), sorted(met.items())))
        states = {'free, issued', 'free, media, issued', 'shown open, issued', 'twice, paid', 'silent, paid', 'silent, media, paid', 'close, paid', D0 + ', paid', D0 + ', issued', D0 + ', media, paid', D0 + ', media, issued', 'wait, paid', 'wait, issued', 'blocked, paid', 'blocked, issued', 'missing, paid', 'missing, issued'}
        self.assertFalse(states - set(met))

    def case(self, wants, steps, media=False, loss=99):
        """One history step by step, judged at its end."""
        x = Life(media)
        for n, step in enumerate(steps):
            if n == loss:
                x.heard, x.known = False, x.inv['status']
            self.assertIn(step, x.possible(), steps[:n])
            x.does(step)
        self.assertEqual((x.wants(), broken(x)), (wants, []))

    def test_V3_1_a_lost_invoice_holds_everybody_whatever_its_sum_is(self):
        """Until a person says that it is settled; and that he can say of each payment, also of two, of a part, and of a page that is still open."""
        for steps in ([P], [P, ('refund a part', 'p0')], [D, P, ('settles', 'p0')], [P, ('dispute', 'p0'), ('won, not here', 'p0')], ['an unknown page']):
            x = Life()
            x.heard, x.known = False, 'issued'
            for step in steps:
                x.does(step)
            books = x.books()
            del books.kept['invoices'][ONE]
            again = lambda before: r.compare(books, x.stripe(), 'acct_x', False, x.at + 60, r.SHOW, (before or {}).get('pages', ()), False, before)
            got = again(None)
            self.assertEqual((r.door(got)['all'], {p['why'] for p in got['pages']} <= {'PAID_INVOICE_UNKNOWN', 'OPEN_PAGE_UNKNOWN'}, advice(got), got['surplus']), (True, True, {}, []), steps)
            for p in got['pages']:
                self.assertTrue(r.door(again(got))['all'])
                p['settled'] = {'at': 1}
            self.assertEqual((r.door(again(got))['all'], ONE in r.door(again(got))['names']), (False, True), steps)

    def test_V3_2_a_person_has_looked_at_the_numbers(self):
        """Money was given back by cheque, or a part is meant so: he releases the invoice, for exactly the numbers that he was shown. Then it is held and named no more, until one of them changes; and he can take it back."""
        x = Life()
        for step in (P, ('refund a part', 'p0'), ('dispute', 'p0'), ('lost', 'p0'), ('won', 'p0')):
            x.does(step)
        got = look(x)
        finance = {**x.books().kept, 'born': {}}

        def says(what, value):
            facts, do = release.about(value, what, ONE, finance)
            do()
            return facts
        self.assertEqual(says('release', got)['numbers'], {'due': DUE, 'stripe': DUE - 50000, 'bank': 0, 'finance': 'issued', 'undecided': [], 'breaks': [], 'missing': False, 'compliance': False})
        named = lambda value: (ONE in r.door(value)['names'], [p['invoice'] for p in value['pages']], r.is_open(value))
        self.assertEqual(named(got), (False, [], {}))
        self.assertEqual(release.about(got, 'release', ONE, finance), (None, None))  # an answer was lost
        x.before = got
        later = look(x)
        self.assertEqual((named(later), r.yes_to(later) == r.yes_to({**later, 'looked': {}})), ((False, [], {}), False))
        says('release-undo', later)
        self.assertEqual(named(later), (True, [ONE], {'held': 1}))
        says('release', later)
        x.before = later
        x.does(('refund a part', 'p0'))
        self.assertEqual(named(look(x)), (True, [ONE], {'held': 1}))
        # not for what Compliance holds, and not for what is not decided
        for steps, why in (([P, 'Compliance refuses'], D0), ([P, ('dispute', 'p0'), ('won, not here', 'p0')], r.WAITS_ON)):
            x = Life()
            for step in steps:
                x.does(step)
            got = look(x)
            self.assertEqual([p['why'] for p in got['pages']], [why])
            with self.assertRaisesRegex(owner_wire.Refused, release.advice.NOTHING_TO_RELEASE):
                release.about(got, 'release', ONE, finance)

    def test_V3_19_the_watch_goes_on_while_a_name_is_held(self):
        """It is paid, Finance shows it open, and there is nothing to do: but if its money is given back later, only a comparison lets the name go. An ordinary debit counts only as what is on its way."""
        for steps, ends in (([P, ('dispute', 'p0'), ('lost', 'p0'), ('won', 'p0')], False), ([P, ('refund', 'p0')], True)):
            x = Life()
            for step in steps:
                x.does(step)
            got, said = look(x), []
            with tempfile.TemporaryDirectory() as root, unittest.mock.patch.object(after_recovery, 'given', lambda root: 0), unittest.mock.patch.object(after_recovery, 'publish', lambda path, raw: said.append(raw)):
                after_recovery.compared(NS(root=pathlib.Path(root)), got, [], x.at)
            self.assertEqual((b'"over":null' not in said[0], r.is_open(got)), (ends, {}), steps)
        x = Life()
        for step in (P, ('dispute', 'p0'), ('lost', 'p0'), ('won', 'p0'), ('refund under way', 'p0')):
            x.does(step)
        self.assertEqual(r.is_open(look(x)), {'held': 1})

    def test_V3_19_the_end_lets_a_debit_go(self):
        """After AT_MOST the watch ends also while a debit is under way. Then nobody compares any more, so its name goes from the door at that moment."""
        x = Life()
        x.does(D)
        got = look(x)
        self.assertEqual((got['quiet'], r.door(got)['names'], got['pages'], r.is_open(got)), ([ONE], [ONE], [], {}))
        with tempfile.TemporaryDirectory() as root, unittest.mock.patch.object(after_recovery, 'given', lambda root: 0), unittest.mock.patch.object(after_recovery, 'door_hears') as hears:
            c = NS(root=pathlib.Path(root))
            recovery_controller.keep_report(c.root, got)
            for now, wants in ((after_recovery.AT_MOST - 1, [ONE]), (after_recovery.AT_MOST + 1, [])):
                after_recovery.compared(c, got, [], now)
                self.assertEqual((after_recovery.report(c.root)['quiet'], hears.call_count), (wants, not wants))

    def test_V3_20_money_by_bank_for_a_void_invoice(self):
        """No page is possible, and nothing at Stripe says it: so the numbers are said."""
        x = Life()
        x.does('a part by bank')
        x.invoice(status='void')
        got = look(x)
        self.assertEqual([(p['why'], p['lost'], p['facts']['bank'], p['facts']['finance']) for p in got['pages']], [(D0, False, 50000, 'void')])
        self.assertEqual((r.door(got)['all'], advice(got)), (False, {}))

    def test_what_compliance_holds(self):
        """By the invoice, by a receipt, by its client: move nothing, and nobody is asked. An old paid invoice of such a client, whose own money is not held, is not named; and a lost invoice goes on holding everybody."""
        def judged(**more):
            x = Life()
            for step in more.get('steps', ()):
                x.does(step)
            for coll, key, rec in more['puts']:
                x.put(coll, key, **rec(x))
            got = look(x)
            return [(p['why'], 'held by Compliance' in p['do'], 'back' in p['do'].replace('give nothing back', '')) for p in got['pages']], ONE in r.door(got)['names']
        hold, client = {'kind': 'refused', 'sanctions': False}, {'leg': 'compliance_hold', 'kind': 'founder_alert', 'status': 'open', 'subject': 'client:acme'}
        named, nothing = ([(D0, True, False)], True), ([], False)
        for steps, puts, wants in (((P,), [('receipts', 'rct_p0', lambda x: {**x.rcts['rct_p0'], 'held_compliance': hold})], named), ((), [('breaks', 'brk_x', lambda x: client)], named), ((P,), [('breaks', 'brk_x', lambda x: client)], nothing),
                                   ((), [('breaks', 'brk_x', lambda x: {**client, 'status': 'resolved'})], nothing), ((), [('breaks', 'brk_x', lambda x: {**client, 'subject': 'client:other'})], nothing),
                                   (('bank', 'bank takes back'), [('invoices', ONE, lambda x: {**x.inv, 'held_compliance': hold})], nothing), ((), [('invoices', ONE, lambda x: {**x.inv, 'held_compliance': hold})], named)):
            self.assertEqual(judged(steps=steps, puts=puts), wants, (steps, puts[0][:2]))
        x = Life()  # void, and its payment is held
        x.does(P)
        x.put('receipts', 'rct_p0', **{**x.rcts['rct_p0'], 'invoice_id': None, 'status': 'unapplied', 'held_compliance': hold})
        x.invoice(status='void')
        got = look(x)
        self.assertEqual((r.door(got)['all'], ['held by Compliance' in p['do'] for p in got['pages']], advice(got)), (True, [True], {}))

    def test_a_match_that_is_over(self):
        """A payment that Finance had matched and has taken back again counts as one too many while more than one is here or can come; one that stands matched does not."""
        f = {'payments': {'pi_1': {'most': 5, 'receipt': 'a'}, 'pi_2': {'most': 0, 'receipt': 'a'}, 'pi_3': {'most': 5, 'receipt': None}}}
        for status, wants in (('matched', ['pi_3']), ('partially_refunded', ['pi_3']), ('refunded', ['pi_1', 'pi_3']), ('charged_back', ['pi_1', 'pi_3']), ('returned', ['pi_1', 'pi_3'])):
            self.assertEqual(list(r.too_much(f, {'a': {'invoice_id': ONE, 'status': status}}, ONE)), wants, status)

    def test_a_break_belongs_to_its_invoice(self):
        """Finance names it by the receipt, by the invoice, by the dispute, or by the media buy: each is an open thing of this invoice."""
        for media, brk in ((False, {'subject': 'zbm:invoice:' + ONE}), (False, {'subject': 'zbm:dispute:du_p0'}), (True, {'subject': 'zbm:buy:fin-buy-1'}), (False, {'receipt_id': 'rct_p0'})):
            x = Life(media)
            for step in (D, ('settles', 'p0'), ('dispute', 'p0'), ('won', 'p0')):
                x.does(step)
            self.assertEqual(look(x)['pages'], [])
            x.put('breaks', 'brk_x', leg='some_leg', status='open', **brk)
            self.assertEqual([p['facts']['breaks'] for p in look(x)['pages']], [['brk_x']], brk)

    def test_V3_22_a_refund_of_which_stripe_says_nothing(self):
        """It may still come, as long as Stripe sends events of it; after that the numbers are said, and a person can release them."""
        x = Life()
        for step in (P, ('dispute', 'p0'), ('lost', 'p0'), ('won', 'p0'), ('refund under way', 'p0')):
            x.does(step)
        x.refunds['re_1']['status'] = None
        for later, why, says in ((60, 'PAID_AND_SHOWN_OPEN', ['a refund']), (r.AGAIN + 60, D0, ['a refund of which Stripe says nothing'])):
            x.at += later
            got = look(x)
            self.assertEqual([p['why'] for p in got['pages']], [why])
            self.assertEqual(r.shows(r.sums(x.books(), x.stripe(), got['missing'], x.at)[ONE])['undecided'], says)

    def test_V3_25_a_release_of_an_invoice_that_is_paid_in_full(self):
        """All that is due is here, or more; Finance shows it open, or paid. A person says that the numbers are right: it is named no more, and nobody is asked for it all the same. What he reads says which of the three it is."""
        full, part, paid = release.advice.STAYS_AT_THE_DOOR, release.advice.HE_IS_ASKED % '1500.00 USD', release.advice.NAMED_NO_MORE
        for steps, says, held in ((['a part by bank'] * 3, full, True), (['a part by bank'] * 4, full, True), (['a part by bank'] * 2, part, False), ([D, 'bank', ('settles', 'p0'), ('Andre closes too early', 'p0')], full, True), ([P, ('dispute a part', 'p0'), ('lost', 'p0')], paid, False)):
            x = Life()
            for step in steps:
                x.does(step)
            finance = {**x.books().kept, 'born': {}}
            for again in range(2):  # and the next comparison leaves it so
                got = look(x)
                if not again:
                    facts, do = release.about(got, 'release', ONE, finance)
                    self.assertTrue(facts['read'].endswith(says), facts['read'])
                    do()
                    x.before = got
                self.assertEqual((ONE in r.door(got)['names'], got['pages'], r.is_open(got), got['quiet']), (held, [], {}, []), steps)
            release.about(got, 'release-undo', ONE, finance)[1]()
            self.assertEqual((ONE in r.door(got)['names'], len(got['pages'])), (True, 1))

    def test_V3_28_released_and_then_the_matched_payment_is_given_back(self):
        """By a transfer of another sum and by page: Finance shows it paid, he is owed the transfer, and a person releases it. Then the payment by page is given back, and Finance opens the invoice at once: before anybody compares again nobody may get a page."""
        x = Life()
        for step in (*['a part by bank'] * 3, P):
            x.does(step)
        got = look(x)
        self.assertEqual(x.finance(), 'paid')
        release.about(got, 'release', ONE, {**x.books().kept, 'born': {}})[1]()
        said = []
        with tempfile.TemporaryDirectory() as root, unittest.mock.patch.object(after_recovery, 'given', lambda root: 0), unittest.mock.patch.object(after_recovery, 'publish', lambda path, raw: said.append(raw)):
            after_recovery.compared(NS(root=pathlib.Path(root)), got, [], x.at)  # long after the 31 days
        self.assertIn(b'"over":null', said[0])
        x.does(('refund', 'p0'))
        self.assertEqual((x.finance(), x.sum(), ONE in r.door(got)['names'], got['pages']), ('issued', DUE, True, []))
        x.before = got
        self.assertEqual([p['why'] for p in look(x)['pages']], [D0])  # and then the numbers are others: he is named again

    def test_V3_5_more_rows_than_a_report_takes(self):
        """Every name goes to the door; and a comparison is refused only if more lost invoices stand than it can show."""
        rows = [{'invoice': 'i%04d' % n, 'lost': n > 440, 'settled': None, 'why': D0, 'page': None, 'payment': None} for n in range(450)]
        shown, more = r.as_many(rows)
        got = {'pages': shown, 'more_held': more}
        self.assertEqual((len(shown), sum(p['lost'] for p in shown), len(more), len(r.door(got)['names']), r.is_open(got)['held'], len(r.door(got)['no_void'])), (400, 9, 50, 450, 450, 450))
        self.assertEqual(r.as_many(rows[:400]), (rows[:400], []))


D, P = 'debit', 'page'
NAMED = {  # the findings of red team 44, the corrections of checker 21 to version 2, the break that Finance opens for every refund (9 c), and what happens every day
    'NEM_1_a_media_buy_whose_dispute_was_lost_and_then_won': (D0, True, 99, D, ('settles', 'p0'), ('dispute', 'p0'), ('lost', 'p0'), ('won', 'p0')),
    'NEM_2_money_that_compliance_holds': ('blocked', False, 99, P, 'Compliance refuses'),
    'NEM_2_paid_twice_and_then_refused': ('blocked', False, 99, D, 'bank', ('settles', 'p0'), 'Compliance refuses'),
    'REV_1_closed_with_the_entry_of_a_refund_that_then_failed': (D0, False, 99, D, 'bank', ('settles', 'p0'), ('refund', 'p0'), ('Andre closes', 'p0'), ('refund fails', 'p0')),
    'REV_1_failed_and_then_closed_with_the_text_of_yesterday': (D0, False, 99, D, 'bank', ('settles', 'p0'), ('refund', 'p0'), ('refund fails', 'p0'), ('Andre closes', 'p0')),
    'REV_2_a_part_is_here_and_finance_shows_it_open': (D0, False, 99, P, ('refund a part', 'p0'), ('dispute', 'p0'), ('lost', 'p0'), ('won', 'p0')),
    'REV_3_paid_twice_and_one_of_them_is_disputed': ('wait', False, 99, D, P, ('settles', 'p0'), ('dispute', 'p1')),
    'V3_3_an_ordinary_debit_under_way': ('wait', False, 99, D),
    'V3_3_won_and_the_money_is_not_back': ('wait', False, 99, P, ('dispute', 'p0'), ('won, not here', 'p0')),
    'V3_18_half_by_bank_and_a_known_debit_under_way': ('wait', False, 99, 'a part by bank', D),
    'V3_18_half_by_bank_and_a_known_debit_that_is_not_heard': ('missing', False, 2, 'a part by bank', D, ('settles', 'p0')),
    'V3_18_half_by_bank_and_a_known_debit_that_bounced': (D0, False, 99, 'a part by bank', D, ('bounces', 'p0')),
    'V3_4_a_discount': ('silent', False, 99, P, ('refund a part', 'p0')),
    'V3_4_a_discount_and_its_break_is_closed': ('silent', False, 99, P, ('refund a part', 'p0'), 'Andre closes the others'),
    'V3_4_a_discount_that_failed': (D0, False, 99, P, ('refund a part', 'p0'), ('refund fails', 'p0')),
    'V3_4_a_discount_under_way': ('wait', False, 99, P, ('refund under way', 'p0')),
    'V3_6_a_refund_failed_and_finance_has_not_heard_it': ('missing', False, 2, P, ('refund', 'p0'), ('refund fails', 'p0')),
    'V3_6_paid_twice_and_a_refund_failed_and_is_not_heard': ('missing', False, 4, D, 'bank', ('settles', 'p0'), ('refund', 'p0'), ('refund fails', 'p0')),
    'V3_6_a_dispute_was_lost_and_then_won_and_is_not_heard': ('missing', False, 3, P, ('dispute', 'p0'), ('lost', 'p0'), ('won', 'p0')),
    'all_is_here_in_two_pieces': (D0, False, 99, 'a part by bank', P, ('refund a part', 'p0'), ('dispute', 'p0'), ('lost', 'p0'), ('won', 'p0')),
    'shown_open_and_the_break_of_another_payment': (D0, False, 99, D, P, ('settles', 'p0'), ('refund', 'p0'), ('dispute', 'p1'), ('lost', 'p1'), ('won', 'p1')),
    'V3_7_the_second_is_back_and_the_break_is_open': ('close', False, 99, D, 'bank', ('settles', 'p0'), ('refund', 'p0')),
    'V3_7_a_media_buy_that_is_flagged': (D0, True, 99, D, ('settles', 'p0'), ('refund a part', 'p0')),
    'REV_1_closed_while_the_money_is_here': (D0, False, 99, D, 'bank', ('settles', 'p0'), ('Andre closes too early', 'p0')),
    'held_by_compliance_on_a_receipt_of_no_invoice': ('blocked', False, 99, D, 'bank', ('settles', 'p0'), 'Compliance refuses', ('refund', 'p0')),
    'a_reversed_refund_and_its_break_is_closed': ('silent', False, 99, P, ('refund a part', 'p0'), ('refund fails', 'p0'), 'Andre closes the others'),
    'V3_8_by_bank_and_by_page': ('twice', False, 99, D, 'bank', ('settles', 'p0')),
    'V3_8_by_page_and_the_transfer_is_one_too_many': (D0, False, 99, 'a part by bank', P),
    'paid_twice_and_the_dispute_of_the_second_was_won': (D0, False, 99, D, P, ('settles', 'p0'), ('dispute', 'p0'), ('won', 'p0')),
    'a_part_by_bank': (D0, False, 99, 'a part by bank'),
    'an_unknown_page': ('wait', False, 0, 'an unknown page'),
    'a_bounced_debit': ('free', False, 99, D, ('bounces', 'p0')),
    'given_back_in_full': ('free', False, 99, P, ('refund', 'p0')),
    'given_back_in_full_and_it_failed': (D0, False, 99, P, ('refund', 'p0'), ('refund fails', 'p0')),
    'given_back_in_full_and_paid_again': ('silent', False, 99, P, ('refund', 'p0'), P),
    'given_back_in_full_and_paid_again_and_it_failed': (D0, False, 99, P, ('refund', 'p0'), P, ('refund fails', 'p0')),
    'paid_twice': ('twice', False, 99, D, P, ('settles', 'p0')),
    'paid_twice_and_a_refund_had_failed': (D0, False, 99, D, 'bank', ('settles', 'p0'), ('refund', 'p0'), ('refund fails', 'p0'), 'Andre closes the others'),  # made again to the same total Finance does not book it
    'two_that_finance_has_matched_both': (D0, False, 99, P, ('refund', 'p0'), 'bank', ('refund fails', 'p0'), 'Andre closes the others'),
    'a_lost_dispute': ('free', False, 99, P, ('dispute', 'p0'), ('lost', 'p0')),
    'a_dispute_lost_and_then_won': ('shown open', False, 99, P, ('dispute', 'p0'), ('lost', 'p0'), ('won', 'p0')),
}
for name, (wants, media, loss, *steps) in NAMED.items():
    setattr(OneSum, 'test_' + name, lambda self, a=(wants, steps, media, loss): self.case(*a))


if __name__ == '__main__':
    unittest.main()
