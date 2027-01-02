"""The line (round 20, ADR 0062). After a recovery every invoice that stood in Finance's log before one place gets a payment page, a void, a cancel or a rejection only by Andre's word, for good; what was made after it is ordinary business.

The record is a file of Finance's owner, kept twice. Nothing that a comparison finds ever opens this door, but for one fact (``ends``): it only adds to ``shut`` (payments and pages at Stripe without an invoice: as long as one stands there is no page for anybody) and to
``numbers`` (those of lost invoices, refused for good). A word of a person opens, and each word names the turn of the record on which it was made, so one that comes late or twice does nothing. What stands here and cannot be read counts as
"everything by word", never as "there was no recovery"."""
import hmac
import json
import threading
import time
from pathlib import Path
from urllib.parse import unquote

import advice
import money_hold
import twice
from leftover import there
from metadata_retirement import read
from owner_wire import Refused, canonical
from recovery_books import after, digest, end_of, touched

NAMES = ('money-line.json', 'money-line-2.json')
HOUR = 3600  # so long a grant can be used
MARKED = 660  # so long a word that waits keeps its mark: a little more than a request can hang (cold_front.LATE)
NO_TOKEN = 401, b'{"detail":"missing or invalid bearer token"}', {'WWW-Authenticate': 'Bearer'}
LATER = 503, money_hold.SENTENCE, {'Retry-After': '60'}
WORDS = ('page', 'void', 'settled', 'settled-undo', 'line', 'look')
DAY = 86400
SHOWN = 200  # names in one answer, which the wire bounds
GRANT = {'kind', 'buy', 'at', 'read_to', 'invoice', 'shown', 'used', 'answer'}


def fresh(of, turn=1, whole=True):
    return {'of': of, 'whole': whole, 'line': None, 'shut': [], 'settled': {}, 'numbers': [], 'grants': {}, 'last': None, 'turn': turn}


def fits(v):
    texts = lambda x: type(x) is list and all(type(n) is str for n in x)
    return type(v) is dict and set(v) == set(fresh('')) and type(v['of']) is str and type(v['whole']) is bool and type(v['turn']) is int and (v['line'] is None or type(v['line']) is str) and texts(v['shut']) and texts(v['numbers']) \
        and type(v['settled']) is dict and type(v['grants']) is dict and all(type(g) is dict and set(g) == GRANT and type(g['at']) is int for g in v['grants'].values()) and (v['last'] is None or type(v['last']) is dict and set(v['last']) == {'word', 'said'})


def stricter(a, b):
    """Two good copies that differ: a writing was cut off between them. What shuts more counts, field by field: so a word that was cut off has not happened, and a use that was cut off has."""
    place = lambda v: int(v['line'].split('-')[0])
    grants = {}
    for n in set(a['grants']) & set(b['grants']):
        g, h = a['grants'][n], b['grants'][n]
        if all(g[k] == h[k] for k in GRANT - {'used', 'answer'}):
            grants[n] = {**g, 'used': g['used'] or h['used'], 'answer': g['answer'] or h['answer']}
    return {'of': a['of'], 'whole': a['whole'] and b['whole'] and a['of'] == b['of'], 'line': None if None in (a['line'], b['line']) or a['of'] != b['of'] else max(a, b, key=place)['line'],
            'shut': sorted({*a['shut'], *b['shut']}), 'numbers': sorted({*a['numbers'], *b['numbers']}), 'settled': {n: t for n, t in a['settled'].items() if n in b['settled'] and n not in (*a['shut'], *b['shut'])},
            'grants': grants, 'last': a['last'] if a['last'] == b['last'] else None, 'turn': max(a['turn'], b['turn'])}


def approves(data):
    """Is this decision an approval, whoever reads it? Every key ``decision`` in it has to say so."""
    found = []

    def pairs(rows):
        found.extend(v for k, v in rows if k == 'decision')
        return dict(rows)
    try:
        json.loads(data, object_pairs_hook=pairs)
    except (ValueError, RecursionError):
        return False
    return bool(found) and all(v == 'approve' for v in found)


def invoice_of(raw, name):
    """The last word of Finance's log about this invoice, or None."""
    rec = None
    for line in raw.splitlines():
        if name.encode() in line:
            for op, v in json.loads(line)['data'].get('ops', ()):
                rec = v['rec'] if op == 'put' and v['coll'] == 'invoices' and v['id'] == name else rec
    return rec


class Line:
    """log: the file of Finance's log. token: what Finance takes for its own service, asked anew each time. front: who was let in, and whether he is through (cold_front)."""

    def __init__(self, control, log, token, front, now=time.time):
        self.control, self.log, self.token, self.front, self.now, self.lock, self.marks = Path(control), Path(log), token, front, now, threading.RLock(), {}

    # ---- the record
    def copies(self):
        return twice.copies(self.control, NAMES, fits, lambda path: json.loads(read(path, 1048576)))

    def record(self):
        """-> the record; None if there never was a recovery. What nobody can read is a record that knows nothing (``turn`` 0)."""
        have = self.copies()
        good = twice.good(have)
        if good:
            return good[0] if len(good) < 2 or good[0] == good[1] else stricter(*good)
        try:
            if False not in have.values() and not any(there(self.control / n) for n in (money_hold.NAME, money_hold.ENDED)):
                return None
        except OSError:
            pass
        return fresh('', 0, False)

    def keep(self, new, turns=1):
        """In both copies, or it has not happened (stricter). What was used or has run out a day ago goes: a file has an end, and what is found has to fit into it."""
        new = {**new, 'turn': new['turn'] + turns, 'grants': {n: g for n, g in new['grants'].items() if self.now() - g['at'] < DAY}}
        twice.write(self.control, self.copies(), new)
        return new

    def books(self):
        """Finance's log as it stands. Its last line may still be on its way, and is not read."""
        for left in (2, 1, 0):
            try:
                raw = self.log.read_bytes()
                return raw[:raw.rfind(b'\n') + 1]
            except OSError:
                if not left:
                    raise
                time.sleep(.2)

    @staticmethod
    def place(v, raw):
        """How many lines of this log are old; None: all, for the line is not known or is not in this log."""
        if v['line'] is None:
            return None
        n, _ = after(raw, v['line'])
        return n or None

    def old(self, v, raw, name):
        """It stands somewhere in the log up to the line, in whatever state: a draft that is approved later is old."""
        n = self.place(v, raw)
        return n is None or any(name.encode() in line for line in raw.splitlines()[:n])

    # ---- the door
    def decides(self, method, target, data=b'', auths=()):
        """-> False: it goes on; an answer of its own; or what is done with Finance's answer before it goes out."""
        path = unquote(target.split('?')[0])
        page, ends = money_hold.PAGE_OF.fullmatch(path), money_hold.ENDS_IN_A_VOID.fullmatch(path) if method != 'GET' else None
        makes = money_hold.MAKES.get(path.rstrip('/')) if method == 'POST' else None
        if not (page or ends or makes):
            return False
        with self.lock:
            v = self.record()
            if v is None:
                return False
            if makes:
                return LATER if not v['whole'] else (409, canonical({'detail': advice.NUMBER_IS_GONE})) if any(money_hold.numbered(*w, order) in v['numbers'] for order in money_hold.orders(data) for w in makes) else False
            if len(auths) != 1 or not hmac.compare_digest(auths[0].encode(), b'Bearer ' + self.token().encode()):
                return NO_TOKEN  # not handed on: Finance might read another header than this door, and then there would be a page without a word
            if ends and path.rstrip('/').endswith('/decision') and approves(data):
                return False
            try:
                raw = self.books()
                return self.page(v, raw, method, page[1]) if page else self.void(v, raw, *ends.groups())
            except OSError:
                return LATER

    def page(self, v, raw, method, name):
        def handed(status, body, used=None):
            if used:
                self.answered(name, used, status, body)
            if status < 300 and name in (money_hold.asked(self.control) or {}):
                money_hold.served(self.control, name)
            return body
        old = self.old(v, raw, name)
        if not v['shut'] and (not old or method != 'GET' and (used := self.uses(v, raw, 'page', name))):
            return (lambda status, body: handed(status, body, used)) if old else handed
        money_hold.told(self.control, name)
        return 409, advice.NO_PAGE_YET

    def void(self, v, raw, name, buy):
        if not self.old(v, raw, name or buy):
            return False
        name = name or next((n for n, g in v['grants'].items() if g['buy'] == buy), '')
        used = self.uses(v, raw, 'void', name)
        return (lambda status, body: (self.answered(name, used, status, body), body)[1]) if used else (409, canonical({'detail': advice.NO_VOID_WITHOUT_A_WORD}))

    def uses(self, v, raw, kind, name):
        """Is there a grant for exactly this, and does all of it still hold? Then it is used up before the request goes on, in both copies. -> when, or None."""
        g, now = v['grants'].get(name), int(self.now())
        if not g or g['kind'] != kind or g['used'] or not 0 <= now - g['at'] < HOUR or self.moved(raw, name, g):
            return None
        try:
            self.keep({**v, 'grants': {**v['grants'], name: {**g, 'used': now}}})
        except (OSError, Refused, RuntimeError):
            return None
        return now

    @staticmethod
    def moved(raw, name, g):
        """Has anything been written since the reading that he was shown: about this invoice, or about money of nobody?"""
        since, rec = touched(raw, g['read_to']), invoice_of(raw, name)
        return since is None or since['nobody'] or name in since['money'] or rec is None or digest(rec) != g['invoice']

    def answered(self, name, used, status, body):
        """What Finance said, beside the use: he has to see why there is no page."""
        try:
            with self.lock:
                v = self.record()
                g = v and v['grants'].get(name)
                if g and g['used'] == used:
                    self.keep({**v, 'grants': {**v['grants'], name: {**g, 'answer': [status, '' if status < 300 else body[:300].decode('utf-8', 'replace')]}}}, 0)
        except (OSError, Refused, RuntimeError):
            pass

    # ---- the orders of the coordinator
    def begins(self, of):
        """With the hold on new money, before anything opens. The same recovery again is the same record."""
        with self.lock:
            v = self.record()
            if v is None or v['of'] != of:
                self.keep(fresh(of, 0))

    def yes(self, turn, report):
        """Before the hold ends. The line goes to the end of the log, and all that stands there is old. The same yes once more, for it was cut off before the hold ended, does it once more."""
        word = digest(['yes', report])
        with self.lock:
            v = self.record()
            if v is None or v['turn'] != turn and (v['last'] or {}).get('word') != word:
                raise Refused(advice.SOMETHING_CHANGED)
            self.keep({**v, 'line': end_of(self.books()), 'whole': True, 'last': {'word': word, 'said': None}})

    def finds(self, body):
        """What a comparison has found: it only shuts. above: the highest turn that the coordinator has seen. A record that is not there, cannot be read or is of before that knows too little: then all is by word until ``line``."""
        with self.lock:
            v = self.record()
            if v is not None and v['turn'] and v['of'] != body['of']:
                raise Refused('the door is of another recovery')
            made = v is None or not v['turn'] or v['turn'] < body['above']
            if made:
                v = {**fresh(body['of'], body['above'], False), 'shut': v['shut'] if v else [], 'numbers': v['numbers'] if v else []}
            shut, numbers = {*v['shut'], *body['shut']} - set(v['settled']), {*v['numbers'], *body['numbers']}
            new, good = made or shut != set(v['shut']) or numbers != set(v['numbers']), twice.good(self.copies())
            if new or len(good) < 2 or good[0] != good[1]:  # or one copy is bad: each comparison makes it good again
                v = self.keep({**v, 'shut': sorted(shut), 'numbers': sorted(numbers)}, int(new))
            return self.says(v)

    def ends(self, names):
        """Pages of which Stripe itself says that they have run out and were never paid (recovery_books.ended). Nobody has paid, so nobody's work can be charged twice: the only thing that a comparison opens. It is no word: the line and ``settled`` stay, and late or twice it is as true as before."""
        with self.lock:
            v = self.record()
            if v and v['turn'] and set(names) & set(v['shut']):
                v = self.keep({**v, 'shut': sorted(set(v['shut']) - set(names))})
            return self.says(v)

    def word(self, body):
        """A person's word, as he was shown it. It counts only on the turn on which it was made; the last one, heard again, gets its own answer again."""
        with self.lock:
            v, do, names, name = self.record(), body['do'], body['names'], digest(body)
            if do == 'look':  # what stands here about it: it changes nothing
                return {**self.says(v or fresh(body['of'], 0, False)), 'grant': v and v['grants'].get(names[0])}
            if v and v['last'] and v['last']['word'] == name:
                return v['last']['said']
            if not v or v['of'] != body['of'] or v['turn'] != body['turn']:
                raise Refused(advice.SOMETHING_CHANGED)
            raw = self.books()
            new = {'page': self.grants, 'void': self.grants, 'settled': self.settles, 'settled-undo': self.unsettles, 'line': self.heals}[do](v, raw, body, names)
            if new is None:
                return {'waits': True}
            said = {'done': do, 'turn': v['turn'] + 1}
            self.keep({**new, 'last': {'word': name, 'said': said}})
            return said

    def grants(self, v, raw, body, names):
        kind, (name,) = body['do'], names
        if money_hold.waits(self.control):
            raise Refused(advice.FIRST_THE_YES)
        if kind == 'page' and v['shut']:
            raise Refused(advice.FIRST_SETTLED)
        rec = invoice_of(raw, name)
        g = {'kind': kind, 'buy': (rec or {}).get('media_buy_id'), 'at': int(self.now()), 'read_to': body['read_to'], 'invoice': body['invoice'], 'shown': body['shown'], 'used': None, 'answer': None}
        if self.moved(raw, name, g):
            raise Refused(advice.SOMETHING_CHANGED)
        return {**v, 'grants': {**v['grants'], name: g}}

    def through(self, body):
        """Is everybody through who was let in before this word? One mark for one word, however often it is given: requests that hang one after the other do not make it longer."""
        name, now = digest(body), time.monotonic()
        mark, at = self.marks.get(name, (None, 0))
        if mark is None or now - at > MARKED:
            mark, at = self.marks[name] = self.front.passed, now
        return self.front.since(mark)

    def settles(self, v, raw, body, names):
        if not v['whole']:
            raise Refused(advice.FIRST_THE_LINE)
        if not set(names) & set(v['shut']):
            raise Refused(advice.NO_SUCH_PAYMENT)
        if not self.through(body):
            return None
        return {**v, 'shut': sorted(set(v['shut']) - set(names)), 'settled': {**v['settled'], **dict.fromkeys(names, int(self.now()))}, 'line': v['line'] and end_of(self.books())}  # read anew: they have ended by now

    def unsettles(self, v, raw, body, names):
        if not set(names) & set(v['settled']):
            raise Refused(advice.NOTHING_TO_TAKE_BACK)
        return {**v, 'shut': sorted({*v['shut'], *(set(names) & set(v['settled']))}), 'settled': {n: t for n, t in v['settled'].items() if n not in names}}

    def heals(self, v, raw, body, names):
        if money_hold.waits(self.control):
            raise Refused(advice.FIRST_THE_YES)
        if v['whole'] and self.place(v, raw) is not None:
            raise Refused(advice.THE_LINE_IS_GOOD)
        return {**v, 'whole': True, 'settled': {}, 'grants': {}, 'line': end_of(self.books())} if self.through(body) else None

    def says(self, v=None):
        """For the status of the owner. None: there never was a recovery."""
        with self.lock:
            v = v or self.record()
            if v is None:
                return None
            try:
                there_ = money_hold.waits(self.control) or self.place(v, self.books()) is not None
            except OSError:
                there_ = True  # one reading that failed is told by the door itself, not as a record that wants healing
            people = money_hold.asked(self.control)
            return {'of': v['of'], 'turn': v['turn'], 'good': v['whole'] and there_, 'shut': v['shut'][:SHOWN], 'count': len(v['shut']), 'settled': dict(sorted(v['settled'].items())[-SHOWN:]), 'asked': money_hold.UNREAD if people is None else digest(sorted(people)) if people else None}
