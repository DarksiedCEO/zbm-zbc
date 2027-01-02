"""A person's word about one invoice or one payment, while a payment at Stripe stands for an invoice that Finance does not know (recovery_books.pages: lost).

As long as one stands, Finance's door makes no page for any invoice: nobody can know which one was made in the place of the lost one. ``release`` lets one invoice go. ``settled`` ends it for one payment: a person knows
whose it is, and says that no invoice for its work will be charged. Each shows first what it is about, and does nothing until the same command comes with the digest of exactly that. Each can be taken back."""
import json
import re
import time

import advice
from advice import NO_KEY, TO_DO
from owner_wire import Refused
from recovery_books import LOOK, OURS, before_a_void, cents, digest, end_of, held_by_name, is_held, paid_in_full, seconds, since, stands, still_released, touched, usd

WHAT = ('release', 'release-undo', 'settled', 'settled-undo')
SHOWN = 40  # rows in one answer, which the wire bounds; the digest is of all
ONLY_TO_READ = ('open_invoices', 'stay_held', 'stay_held_read', 'before_a_void')  # they help to find out whose a payment is. In a business that works they change all the time, and what was ordered since the showing is held anyway (came_between)
FROM = 'from-([1-9][0-9]{0,5})'  # in the place of the digest: the rows from there on


def kept(raw):
    """What Finance has now: its invoices its receipts and its breaks, by the last word of its own log. It is asked anew each time."""
    out, born = {'invoices': {}, 'receipts': {}, 'breaks': {}, 'stripe_sessions': {}}, {}
    for n, line in enumerate(raw.splitlines(), 1):
        record = json.loads(line)
        for op, value in record['data'].get('ops', ()):
            if op == 'put' and value['coll'] in out:
                out[value['coll']][value['id']] = value['rec']
                if value['coll'] == 'invoices':
                    born.setdefault(value['id'], (n, seconds(record.get('at'))))
    return {**out, 'born': born}


def of(invoice, rec):
    return {'invoice': invoice, 'client': rec['client_id'], 'cents': cents(rec['total']), 'status': rec['status'], 'made': str(rec.get('drafted_at') or '')[:10]}


def unexplained(value):
    return [{k: p[k] for k in ('invoice', 'payment', 'page', 'cents', 'made', 'why')} for p in value['pages'] if stands(p)]


def whose(rows, finance):
    """The clients of these payments; None among them: of one of them nobody knows it. Only of an invoice that is void Finance knows it."""
    return {(finance['invoices'].get(p['invoice']) or {}).get('client_id') for p in rows}


def stays(rows, finance, backup_lines):
    """What may be for the same work stays held by its name when a person has settled the payment, until he releases or voids it: the open invoices that were made since the loss, of this client; and if nobody knows whose the payment is, of everybody."""
    clients, created, out = whose(rows, finance), min(p.get('created', 0) for p in rows), []
    for n, rec in sorted(finance['invoices'].items()):
        had = [{'page': s, 'ends': x.get('expires_at')} for s, x in sorted(finance['stripe_sessions'].items()) if x.get('invoice_id') == n]
        if (rec['client_id'] in clients or None in clients) and since(*finance['born'].get(n, (0, 0)), backup_lines, created) and rec['status'] not in ('paid', 'void') and n not in {p['invoice'] for p in rows}:
            out.append({**of(n, rec), 'pages': had})
    return out


def right(look, more):
    """What a person reads before he says that the numbers of an invoice are right as they are. more: it is held for a payment as well."""
    ends = advice.STAYS_AT_THE_DOOR if paid_in_full(look) else advice.NAMED_NO_MORE if look['facts']['finance'] in ('paid', 'void') else advice.HE_IS_ASKED % usd(look['facts']['due'])
    return advice.ARE_THE_NUMBERS_RIGHT + (advice.IS_IT_THE_SAME_WORK + ': ' if more else '') + advice.IF_THEY_ARE + ends


def about(value, what, name, finance):
    """What a person has to see before he says it. -> (the facts, how it is done to the report); (None, None) if it stands so already."""
    undo, released = what.endswith('undo'), value.setdefault('released', [])
    held, let_go, answers = value.setdefault('stay_held', {}), value.setdefault('let_go', {}), value.setdefault('released_for', {})
    if what.startswith('release'):
        rec, entry = finance['invoices'].get(name), held_by_name(value).get(name)
        if not re.fullmatch(OURS, name) or rec is None:
            raise Refused('Finance does not know this invoice')
        if not undo and value.get('look_again'):
            raise Refused(advice.FIRST_THE_SECOND_LOOK)
        looked = value.setdefault('looked', {})
        look = next((p for p in value['pages'] if p['invoice'] == name and p['why'] == LOOK and not p['facts']['compliance']), None)  # its numbers do not add up, and he says that they are right as they are
        if undo and name not in answers and name not in let_go and name not in looked:
            return None, None
        if not undo and entry is None and not (look and not unexplained(value)):
            if (name in let_go or name in looked) and not look and (name in released or not unexplained(value)):
                return None, None
            if not unexplained(value) or any(p['invoice'] == name and p is not look for p in value['pages']):  # a payment names this very one
                raise Refused(advice.NOTHING_TO_RELEASE)
        said = advice.TAKES_THE_RELEASE_BACK if undo else right(look, entry or unexplained(value)) if look else advice.IS_IT_THE_SAME_WORK
        why = [{k: p[k] for k in ('invoice', 'payment', 'page', 'cents', 'made', 'why')} for p in value['pages'] if entry and p['page'] in entry['for'] and not stands(p)]

        def let():
            if undo and name in looked:
                value['pages'] = sorted([*value['pages'], looked.pop(name)], key=lambda p: (p['invoice'], p['page'] or ''))
            if look and not undo:
                value['pages'].remove(look)
                looked[name] = look
            if undo:
                value['released'] = sorted({*released} - {name})
                answers.pop(name, None)
                if name in let_go:
                    held[name] = entry_of(name, rec, {*let_go.pop(name), *held.get(name, {}).get('for', ())})
                return
            if unexplained(value):
                value['released'] = sorted({*released, name})
                answers[name] = sorted({*answers.get(name, ()), *(p['page'] for p in value['pages'] if stands(p))})  # these, and no later one
            if entry:  # it answers for the payments that it is held for now, and for no later one
                let_go[name] = sorted({*let_go.get(name, ()), *held.pop(name)['for']})
        return {**of(name, rec), 'unexplained': unexplained(value) + why, **({'held_for_pages': entry['for']} if entry else {}), **({'numbers': look['facts']} if look and not undo else {}), 'read': said}, let
    rows = [p for p in value['pages'] if name in (p['payment'], p['page']) and p['lost']]
    if not rows:
        raise Refused(advice.NOT_BY_A_WORD if any(name in (p['payment'], p['page']) for p in value['pages']) else advice.NO_SUCH_PAYMENT)
    if not any(p.get('settled') for p in rows) if undo else all(p.get('settled') for p in rows):
        return None, None  # nothing is left to be done
    sums, clients = {p['cents'] for p in rows}, whose(rows, finance) - {None}
    newest = sorted(((n, rec) for n, rec in finance['invoices'].items() if rec['status'] not in ('paid', 'void')), key=lambda x: (str(x[1].get('drafted_at')), x[0]), reverse=True)
    open_ones = sorted((of(n, rec) for n, rec in newest), key=lambda i: -(i['cents'] in sums) - (i['client'] in clients))  # what is most like it first, then the newest
    facts = {'payment': [{k: p[k] for k in ('cents', 'made', 'page', 'payment', 'invoice')} for p in rows], 'open_invoices': open_ones, 'read': advice.TAKES_THE_WORD_BACK if undo else advice.IS_ONE_OF_THESE_THE_SAME_WORK}
    enter = [] if undo else stays(rows, finance, value.get('backup_lines'))
    if enter:
        facts.update(stay_held=enter, stay_held_read=advice.STAY_HELD)
    void = None if undo else before_a_void(finance['breaks'], rows)
    if void:
        facts['before_a_void'] = void

    def do():
        its = {p['page'] for p in rows}
        value['look_again'] = sorted({*value.get('look_again', ())} - its if undo else {*value.get('look_again', ()), *its})
        for p in rows:
            p['settled'] = None if undo else {'at': int(time.time())}
        for n in [n for n, x in answers.items() if undo and its & set(x)]:  # who was released while this payment stood was released for it
            del answers[n]
            value['released'] = sorted({*value['released']} - {n})
        for table in (held, let_go) if undo else ():  # as if it had not been said: the next word is a new question
            for n in list(table):
                left = sorted({*(table[n]['for'] if table is held else table[n])} - its)
                if not left:
                    del table[n]
                elif table is held:
                    held[n]['for'] = left
                else:
                    let_go[n] = left
        for i in enter:  # also one that was released before: that was said while this payment had no word yet
            n = i['invoice']
            held[n] = entry_of(n, finance['invoices'][n], {*held.get(n, {}).get('for', ()), *its})
        value.update(still_released(value, value['pages']))  # a release does not answer for a payment that it was not shown (item 104)
    return facts, do


def stands_here(value, what, name):
    """Is this word written down already, and for all that it would be said for now? By the report alone, for that can be asked whatever is away."""
    if what == 'settled':
        rows = [p for p in value['pages'] if name in (p['payment'], p['page']) and p['lost']]
        return bool(rows) and all(p.get('settled') for p in rows)
    given = name in value.get('released', ()) if unexplained(value) else name in value.get('let_go', {}) or name in value.get('looked', {})
    return what == 'release' and given and name not in held_by_name(value) and not any(p['invoice'] == name for p in value['pages'])


def entry_of(name, rec, pages):
    return {'for': sorted(pages), 'client': rec['client_id'], 'cents': cents(rec['total']), 'rests': False}


def some(facts, what, name, start):
    """As many rows as one answer takes, and how the others are shown."""
    out = dict(facts)
    for key in ('open_invoices', 'unexplained', 'stay_held'):
        rows = facts.get(key, [])
        out.update({key: rows[start - 1:start - 1 + SHOWN]} if key in facts else {})
        if len(rows) > start - 1 + SHOWN:
            out.update(and_more=len(rows) - (start - 1 + SHOWN), the_rest=advice.THE_REST % (what, name, start + SHOWN))
    return out


def begins(c, what, name, shown):
    """It reads Finance's whole log, which may take longer than an answer: so it is work, and whoever asks hears how far it is. The same command once more while it works is the same one."""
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


def works(c, asked):
    import after_recovery
    from recovery_controller import REPORTS, keep_report, observation
    from supervisor_log import word
    what, name, shown = asked
    undo = what.endswith('undo')
    try:
        after_recovery.door_asked(c)
        value = after_recovery.report(c.root)
        if value.get('one_copy'):
            raise Refused(advice.ONE_COPY)
        why = None
        if not undo:  # what lets something out is made of this moment: when he reads it, and when he says it
            why = NO_KEY if not c.stripe_key else None if after_recovery.compare_again(c) else c.why_not
            value = after_recovery.report(c.root)
            if why and not stands_here(value, what, name):
                raise Refused(advice.NOTHING_IS_LET_OUT % why + TO_DO[why])
        try:
            finance = kept(observation(c, 'finance', 'finance-log', after_recovery.newer(c)))
        except (Refused, OSError):
            if what != 'settled-undo' and not why:
                raise
            finance = kept(b'')  # to take the word back only shuts the door, and that works also when its log cannot be read
        facts, do = about(value, what, name, finance) if not why else (None, None)
        if facts is None:
            if undo and not shown:
                raise Refused(advice.NOTHING_TO_TAKE_BACK)
            on = max((p['settled']['at'] for p in value['pages'] if name in (p['payment'], p['page']) and p.get('settled')), default=0)
            if 0 < len(after_recovery.on_the_disk(c.root, value)) < 2:
                keep_report(c.root, value)  # the disk had taken only one copy
            said = {'state': 'DONE', 'already': 'already done' + (', on ' + after_recovery.utc(on) if on else ''), **({'next': advice.STANDS_UNCOMPARED % why + TO_DO[why]} if why else {})}  # an answer was lost
        else:
            sha, start = digest([what, name, {k: v for k, v in facts.items() if k not in ONLY_TO_READ}]), re.fullmatch(FROM, shown or '')
            if shown == sha:
                do()
                value.pop('read_once_more', None)
                value.pop('made_anew', None)  # he has begun to say it again
                if not value.get('look_again'):
                    value.pop('look_again', None)
                try:
                    keep_report(c.root, value)
                except OSError:
                    there = after_recovery.copies_of_the_report(c.root)
                    raise Refused(advice.HALF_WRITTEN if REPORTS[0] in after_recovery.on_the_disk(c.root, value) else advice.NOT_WRITTEN if there[REPORTS[0]] else advice.NOT_KNOWN) from None
                if (getattr(c, 'check', None) or {}).get('state') != 'RUNNING':  # one that waits compares after this word, and says what stands then
                    c.check = None  # a yes names what stands now
                said = {'state': 'DONE', **({k: v for k, v in some(facts, what, name, 1).items() if k.startswith('stay_held')})}  # what was ordered since the showing he has not seen yet
            else:
                said = {'state': 'SHOWN', 'shown': some(facts, what, name, int(start[1]) if start else 1), 'sha256': sha, 'next': (advice.IT_HAS_CHANGED + (advice.IT_STANDS if stands_here(value, what, name) else '') if shown and not start else '') + advice.THEN_WITH_DIGEST % (what, name, sha)}
        if said['state'] == 'DONE':
            late = False
            try:
                after_recovery.names_stand(c)
            except Refused as exc:  # it is written down here, and the look sends it until Finance has it
                late = str(exc) == advice.ORDERED_SINCE
                said = said if late else {**said, 'state': 'NOT_IN_FORCE_YET', 'next': advice.NOT_IN_FORCE_YET}
            if said['state'] == 'DONE' and (late or after_recovery.report(c.root).get('look_again')):
                try:
                    new = came_between(c)
                    if new:
                        said = {**said, 'held_too': new, 'next': advice.HELD_TOO}
                except (Refused, OSError) as exc:
                    c.look_why = None if str(exc) == advice.ORDERED_SINCE else after_recovery.reason(exc)
                    said = said if undo else {**said, 'state': 'IN_FORCE', 'next': advice.IN_FORCE}  # what shuts is in force
            if what == 'release' and name in after_recovery.report(c.root).get('since', ()):
                said = {**said, 'state': 'NOT_IN_FORCE_YET', 'next': advice.MONEY_CAME}
    except Refused as exc:
        said = {'state': 'REFUSED', 'why': str(exc)[:600]}
    except Exception as exc:  # noqa: BLE001 - it has released nothing
        said = {'state': 'REFUSED', 'why': word(exc)}
    c.release = {**said, 'asked': asked}


def came_between(c):
    """Between the reading that a list was made of and the moment when the door takes it, something may have moved in Finance, and then the door refuses what opens (recovery_owner.names). Finance's log is read once more, to its end, and the list goes again. What is
    new there is not judged, for Stripe was not read: an invoice that money can hang on since stays held if the door held it (``since``), until the next comparison, which is made soon; money of which nobody can tell whose it is lets nothing open until then.
    And after a word ``settled``: what was ordered meanwhile may be the same work, and is held for that payment (stays). What is ordered after that is free. It is done by the word itself or by the look. -> what is held for a payment that was settled."""
    import after_recovery
    from recovery_controller import keep_report, observation
    new = {}
    for _ in range(5):
        value = after_recovery.report(c.root)
        if value.get('one_copy'):
            break
        raw, held, payments = observation(c, 'finance', 'finance-log', after_recovery.newer(c)), value.setdefault('stay_held', {}), {}
        moved = touched(raw, value.get('log_end'), {p: n for n, f in value.get('seen', {}).items() for p in f['payments']})
        if moved is None or moved['nobody']:
            c.stuck, c.soon = True, getattr(c, 'soon', None) or int(time.time())
            raise Refused(advice.ORDERED_SINCE)
        finance = kept(raw)
        for p in value['pages']:
            if p['page'] in value.get('look_again', ()) and p.get('settled'):
                payments.setdefault(p['payment'] or p['page'], []).append(p)
        for rows in payments.values():
            its = {p['page'] for p in rows}
            for i in stays(rows, finance, value.get('backup_lines')):
                n, before = i['invoice'], set(held.get(i['invoice'], {}).get('for', ()))
                if its - before:
                    new[n] = i
                held[n] = {**entry_of(n, finance['invoices'][n], before | its), 'pages': i['pages']}
        at_door = getattr(c, 'at_door', None)
        value.update(since=sorted({*value.get('since', ()), *(n for n in moved['money'] if at_door is None or is_held(at_door, n))}), log_end=end_of(raw), read_once_more=True)
        keep_report(c.root, value)
        try:
            after_recovery.names_stand(c)
        except Refused as exc:
            if str(exc) == advice.ORDERED_SINCE:
                continue
            raise
        if {value.pop(k, None) is None for k in ('look_again', 'read_once_more')} != {True}:
            keep_report(c.root, value)
        c.look_why = None
        break
    else:
        raise Refused(advice.ORDERED_SINCE)
    return list(new.values())


# ---- whoever asked for a page and was told that we contact him
def who(asked, finance):
    """asked: {invoice: [first, last]} of Finance's door. Only what Finance knows as open: a name that somebody made up is nobody."""
    return [{**of(n, finance['invoices'][n]), 'first': first, 'last': last} for n, (first, last) in sorted(asked.items()) if finance['invoices'].get(n, {}).get('status', 'void') not in ('paid', 'void')]
