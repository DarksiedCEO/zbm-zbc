"""A person's word after a recovery, for the door of Finance (money_line). ``page``: one payment page for one invoice of before. ``void``: one void, cancel or rejection of one. ``settled``: he knows whose a payment without an invoice is, and pages are made
again. ``line``: a record at the door that nobody can read is made anew.

Each compares first, shows what it is about, and does nothing until the same command comes with the digest of exactly that. What was said stands only at the door, so the same command once more first hears how it stands there."""
import json
import re
import time

import advice
from advice import NO_KEY, TO_DO
from owner_wire import NoAnswer, Refused, again, canonical
from recovery_books import OURS, before_a_void, cents, digest, name_of, usd
from under_way import LATE

WHAT = ('page', 'void', 'settled', 'settled-undo', 'line')
ROWS, BYTES = 40, 24000  # in one answer, which the wire bounds; the digest is of all
LISTS = ('open_invoices', 'without_an_invoice', 'of_this_client')
ONLY_TO_READ = ('open_invoices', 'before_a_void', 'last')  # they help him to find out. In a business that works they change all the time
FROM = 'from-([1-9][0-9]{0,5})'  # in the place of the digest: the rows from there on
HOUR = 3600  # money_line.HOUR; a test lays them side by side


def kept(raw):
    """What Finance has now: its invoices, its receipts, its breaks and its pages, by the last word of its own log. It is asked anew each time."""
    out = {'invoices': {}, 'receipts': {}, 'breaks': {}, 'stripe_sessions': {}}
    for line in raw.splitlines():
        for op, value in json.loads(line)['data'].get('ops', ()):
            if op == 'put' and value['coll'] in out:
                out[value['coll']][value['id']] = value['rec']
    return out


def of(invoice, rec):
    return {'invoice': invoice, 'client': rec['client_id'], 'cents': cents(rec['total']), 'status': rec['status'], 'made': str(rec.get('drafted_at') or '')[:10]}


def is_open(rec):
    return rec['status'] not in ('paid', 'void')


def no_page(f):
    """Why an invoice of before gets no page, also by his word. THE ONE PLACE for it: Finance's page always asks for the whole sum (svc_stripe.py), so whatever of it is here or can still come he would pay twice. f: its numbers (recovery_books.of_one)."""
    return ([advice.ONLY_AN_ISSUED_ONE % f['finance']] if f['finance'] != 'issued' else []) + something_is_here(f)


def no_void(f):
    """Why it is not voided, cancelled or rejected: his money, or the page on which he can pay, would outlive it."""
    return ([advice.IT_HAS_ENDED % f['finance']] if f['finance'] in ('paid', 'void') else []) + something_is_here(f) + ([advice.ITS_PAGE_IS_OPEN % ', '.join(f['open_pages'])] if f['open_pages'] else [])


def something_is_here(f):
    here = f['stripe'] + f['bank']
    out = [advice.COMPLIANCE_HOLDS_IT] if f['compliance'] else []
    out += [advice.ITS_LINE_FIRST] if f['missing'] else []
    out += [advice.IT_IS_UNDER_WAY % ' and '.join(f['undecided'])] if f['undecided'] else []
    out += [advice.A_PART_IS_HERE % (usd(here), usd(f['due'])) + (advice.BOOK_THE_TRANSFER_BACK % ' and '.join(map(str, f['entries'])) if f['entries'] else '')] if here else []
    return out or ([advice.ITS_NUMBERS_DO_NOT_FIT] if f['state'] != 'free' else [])


def a_row(p):
    return {'name': name_of(p), **{k: p[k] for k in ('cents', 'made', 'page', 'payment', 'invoice')}, 'settled': bool(p.get('settled'))}


def about(value, what, name, finance, says):
    """What he has to see before he says it. -> (the facts; the names that the door hears; what else goes with the word)."""
    lost = [p for p in value['pages'] if p['lost']]
    if what in ('page', 'void'):
        rec, f = finance['invoices'].get(name), value['invoices'].get(name)
        if not re.fullmatch(OURS, name) or rec is None:
            raise Refused('Finance does not know this invoice')
        if f is None or f['finance'] != rec['status']:
            raise Refused(advice.SOMETHING_CHANGED)
        why = ([advice.FIRST_SETTLED + ': ' + ', '.join(says['shut'][:8])] if what == 'page' and says['shut'] else []) + (no_page if what == 'page' else no_void)(f)
        if why:
            raise Refused((advice.NO_PAGE_FOR_IT if what == 'page' else advice.NO_VOID_FOR_IT) + '; '.join(why))
        others = [{'invoice': n, 'numbers': x} for n, x in value['invoices'].items() if n != name and x['client'] == rec['client_id'] and (x['stripe'] or x['bank'] or x['most'] or x['undecided'])]
        return {**of(name, rec), 'numbers': f, 'without_an_invoice': list(map(a_row, lost)), 'of_this_client': others, 'read': advice.IS_IT_THE_SAME_WORK if what == 'page' else advice.IS_IT_TO_END}, [name], {'read_to': value['log_end'], 'invoice': digest(rec)}
    still = sorted(((n, rec) for n, rec in finance['invoices'].items() if re.fullmatch(OURS, n) and is_open(rec)), key=lambda x: (str(x[1].get('drafted_at')), x[0]), reverse=True)
    if what == 'line':
        return {'open_invoices': [of(n, rec) for n, rec in still], 'without_an_invoice': list(map(a_row, lost)), 'read': advice.ALL_OF_THESE_BY_WORD}, ['line'], {}
    rows = [p for p in lost if name in (p['payment'], p['page'])]
    if name not in (says['settled'] if what == 'settled-undo' else says['shut']):
        better = next((name_of(p) for p in rows if name_of(p) in says['shut']), None)
        raise Refused(advice.NOTHING_TO_TAKE_BACK if what == 'settled-undo' else advice.IT_HAS_A_PAYMENT % better if better else advice.NO_SUCH_PAYMENT)
    sums, clients = {p['cents'] for p in rows}, {(finance['invoices'].get(p['invoice']) or {}).get('client_id') for p in rows} - {None}
    facts = {'payment': [a_row(p) for p in rows] or [{'name': name, 'made': None}], 'open_invoices': sorted((of(n, rec) for n, rec in still), key=lambda i: -(i['cents'] in sums) - (i['client'] in clients)),  # what is most like it first, then the newest
             'read': advice.TAKES_THE_WORD_BACK if what == 'settled-undo' else advice.WHOSE_IT_IS if rows else advice.IT_IS_GONE}
    void = before_a_void(finance['breaks'], rows)
    return {**facts, **({'before_a_void': void} if void and what == 'settled' else {})}, [name, *(p['page'] for p in rows if p['payment'] == name and p['page'] in says['shut'])], {}


def some(facts, what, name, start):
    """As many rows as one answer takes, and how the others are shown."""
    out, left = {**facts, **{k: [] for k in LISTS if k in facts}}, 0
    for key in (k for k in LISTS if k in facts):
        rows = facts[key][start - 1:]
        for row in rows[:ROWS]:
            if len(canonical({**out, key: [*out[key], row]})) > BYTES:
                break
            out[key].append(row)
        if len(out[key]) < len(rows):
            left, out['and_more'] = max(left, 1), max(out.get('and_more', 0), len(rows) - len(out[key]))
            out['the_rest'] = advice.THE_REST % (what + ('' if what == 'line' else ' ' + name), start + max(1, len(out[key])))
    return out


def stands(g, now):
    """What became of his last word about this invoice, by the record at the door."""
    from after_recovery import utc
    if g['used']:
        status, text = g['answer'] or (None, '')
        return advice.IT_WAS_USED % utc(g['used']) + (advice.FINANCE_SAID % (status, text) if status and status >= 300 else advice.NOBODY_KNOWS_THE_ANSWER if not status else '')
    return advice.IT_STANDS_UNTIL % utc(g['at'] + HOUR) if 0 <= now - g['at'] < HOUR else advice.IT_HAS_RUN_OUT % utc(g['at'] + HOUR)


def already(says, what, name, shown, now):
    """Is this very word written down at the door? By the door alone, for that can be asked whatever else is away."""
    from after_recovery import utc
    g = says['grant']
    if what in ('page', 'void'):
        return {'state': 'DONE', 'already': stands(g, now)} if shown and g and g['shown'] == shown else None
    if what == 'settled' and name in says['settled']:
        return {'state': 'DONE', 'already': 'already done, on ' + utc(says['settled'][name])}
    return {'state': 'DONE', 'already': 'already done'} if what == 'settled-undo' and name in says['shut'] else None


def begins(c, what, name, shown):
    """It compares, which takes longer than an answer: so it is work, and whoever asks hears how far it is. The same command once more while it works is the same one."""
    import after_recovery
    asked, now = [what, name, shown], getattr(c, 'release', None)
    if now and now['state'] != 'RUNNING' and after_recovery.under_way(c):
        c.check_worker.join(1)  # it has said its word, and its thread is just ending
    if after_recovery.under_way(c):
        if now and now['state'] == 'RUNNING' and now['asked'] == asked:
            return now
        raise Refused('a comparison is under way; give it again when it has ended')
    c.release = {'state': 'RUNNING', 'asked': asked}
    after_recovery.begins(c, lambda c: works(c, asked))
    return c.release


def says_it(c, what, names, turn, shown=None, read_to=None, invoice=None):
    """One order to the door, until it is through there: who was let in before a word that moves the line is waited for."""
    import after_recovery
    body, end = {'member': 'finance', 'boot': c.doc['boots']['finance'], 'action': 'money-line', 'of': after_recovery.of(c.root), 'do': what, 'names': names, 'turn': turn, 'shown': shown, 'read_to': read_to, 'invoice': invoice}, time.monotonic() + LATE + 60
    while True:
        said = again(lambda: c.clients['finance'].call('/submit', body))
        if not said.get('waits'):
            return said
        if time.monotonic() > end:
            raise Refused(advice.SOMEBODY_HANGS)
        time.sleep(2)


def works(c, asked):
    import after_recovery
    from recovery_controller import observation
    from supervisor_log import word
    what, name, shown = asked
    try:
        now = int(time.time())
        says = says_it(c, 'look', [name], 0)
        said = already(says, what, name, shown, now)
        if said is None:
            if what in ('page', 'void', 'line') and after_recovery.held(c.root):
                raise Refused(advice.FIRST_THE_YES)
            if what == 'line' and says['good']:
                raise Refused(advice.THE_LINE_IS_GOOD)
            if what != 'settled-undo':  # that one only shuts
                why = NO_KEY if not c.stripe_key else None if after_recovery.compare_again(c) else c.why_not
                if why:
                    raise Refused(advice.NOTHING_IS_LET_OUT % why + TO_DO[why])
            last, says = says['grant'], after_recovery.tell_door(c)  # what was just found shuts before the word is judged
            finance = kept(observation(c, 'finance', 'finance-log', after_recovery.newer(c)))
            facts, names, more = about(after_recovery.report(c.root), what, name, finance, says)
            facts.update({'last': stands(last, now)} if last else {})
            sha, start = digest([what, name, {k: v for k, v in facts.items() if k not in ONLY_TO_READ}, last and last['shown']]), re.fullmatch(FROM, shown or '')
            if shown == sha:
                turn = says_it(c, what, names, says['turn'], sha, **more)['turn']
                after_recovery.counted(c, turn)
                after_recovery.door_hears(c)
                if what not in ('page', 'void') and (getattr(c, 'check', None) or {}).get('state') != 'RUNNING':
                    c.check = None  # a yes names what stands now
                said = {'state': 'DONE', 'next': {'page': advice.SEND_HIM_A_PAGE, 'void': advice.NOW_VOID_IT, 'settled': advice.PAGES_AGAIN, 'line': advice.PAGES_AGAIN}.get(what, advice.NO_PAGE_FOR_ANYBODY)}
            else:
                said = {'state': 'SHOWN', 'shown': some(facts, what, name, int(start[1]) if start else 1), 'sha256': sha, 'next': (advice.IT_HAS_CHANGED if shown and not start else '') + advice.THEN_WITH_DIGEST % (what + ('' if what == 'line' else ' ' + name), sha)}
    except NoAnswer:
        said = {'state': 'REFUSED', 'why': advice.FINANCE_IS_SILENT}
    except Refused as exc:
        said = {'state': 'REFUSED', 'why': str(exc)[:2000]}
    except Exception as exc:  # noqa: BLE001 - it has opened nothing
        said = {'state': 'REFUSED', 'why': word(exc)}
    c.release = {**said, 'asked': asked}


# ---- whoever asked for a page and was told that we contact him
def who(asked, finance):
    """asked: {invoice: [first, last]} of Finance's door. Only what Finance knows as open: a name that somebody made up is nobody."""
    return [{**of(n, finance['invoices'][n]), 'first': first, 'last': last} for n, (first, last) in sorted(asked.items()) if finance['invoices'].get(n, {}).get('status', 'void') not in ('paid', 'void')]
