#!/usr/bin/env python3
"""REHEARSAL of store growth, before opening and off production (Gate 5, N24). Made-up clients, local temp folders, no network but
loopback. It writes nothing to production and proves nothing about production: numbers measured there replace these.

    python3 -B devtools/capacity_rehearsal.py [--clients 50] [--msa-bytes 24576] [--sow-bytes 8192] [--json]

It runs the real application code of Legal, the client acceptance page, Finance, Compliance and SEO, each on a real data directory,
through their HTTP interfaces in one process per group, and measures after every client what the backup counts: all files under
the data directory (deploy/docker/maintenance/cold/cold_capture.py). The ledger is the real program only with LEDGER_BIN=<server
binary>; it then receives, over HTTP, exactly the events the other four recorded. Without LEDGER_BIN its row is CALCULATED from
those events and the record format of services/ledger-rust/src/lib.rs, and says so.
What is a stand-in, always: the partner departments that a service asks (their answers are the services' own test doubles), the
bank, Stripe, the audited web site (a small local one), and the clock."""
import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ROOT / 'services'
PROFILE = ROOT / 'deploy/gate5/capacity_profile.json'
spec = importlib.util.spec_from_file_location('capacity_report', ROOT / 'deploy/gate5/capacity_report.py')
report = importlib.util.module_from_spec(spec)  # the sitting's own check: what half of a limit is, and what is over it, stands there
spec.loader.exec_module(report)
STORES = ('ledger', 'legal', 'compliance', 'finance', 'seo')
FILE_LIMIT = report.SOURCE_FILES  # cold_capture.source_inventory refuses a store with more files; pinned to it by test_capacity_rehearsal.py
SHOWN = (1, 10, 50)
CONTROL_RUNS = 28  # seven days of Compliance's own scheduler
IDLE_DESK_DAYS = 7
CONTROL_INTERVAL_S = 21600  # COMPLIANCE_SCHEDULER_INTERVAL_SECONDS, its default
YEAR_S = 365 * 86400
# What one more client, and one day without any new client, may write: measured on 2026-12-24 and rounded up by about 5 %. A change that needs
# more turns services/client-portal-py/tests/test_capacity_budget.py red: raise a number here only together with the limit of clients in
# docs/deploy/gate5-cutover.md. A change that writes less lowers it.
CLIENT_BUDGET = {'ledger': {'bytes': 25000, 'files': 0}, 'legal': {'bytes': 63000, 'files': 5}, 'compliance': {'bytes': 3800, 'files': 0},
                 'finance': {'bytes': 14000, 'files': 0}, 'seo': {'bytes': 34500, 'files': 0}}
# What the five stores hold before the first client.
EMPTY_BUDGET = {'ledger': {'bytes': 41500, 'files': 3}, 'legal': {'bytes': 68000, 'files': 6}, 'compliance': {'bytes': 250500, 'files': 2},
                'finance': {'bytes': 98000, 'files': 2}, 'seo': {'bytes': 2100, 'files': 2}}
DAY_BUDGET = {'ledger': 44500, 'compliance': 30500}
EVENT_FIELDS = ('event_id', 'department', 'event_type', 'actor', 'subject_id', 'payload_sha256', 'summary')


def measure(folder):
    """What the backup counts: every file under the store's directory."""
    files = [p for p in Path(folder).rglob('*') if p.is_file()]
    return {'bytes': sum(p.stat().st_size for p in files), 'files': len(files)}


# --------------------------------------------------------------------------- the workers (one process per group of programs)
def use(name):
    """This service's src and tests first on sys.path, without the modules of another service (they share names)."""
    service = SERVICES / name
    for mod, value in list(sys.modules.items()):
        f = getattr(value, '__file__', None) or ''
        if f.startswith(str(SERVICES)) and not f.startswith(str(service)):
            del sys.modules[mod]
    sys.path[:] = [p for p in sys.path if not p.startswith(str(SERVICES))]
    sys.path[:0] = [str(service / 'src'), str(service / 'tests')]


def no_network():
    import socket
    real = socket.socket.connect

    def connect(self, address):
        if not (isinstance(address, tuple) and address[0] == '127.0.0.1'):
            raise RuntimeError('network access attempted in the rehearsal')
        return real(self, address)
    socket.socket.connect = connect


class Track:
    """Per store: the size after set-up and after every client; the ledger events of each of those stages."""

    def __init__(self, folders, ledgers):
        self.folders, self.ledgers = folders, ledgers
        self.seen = [0] * len(ledgers)
        self.sizes, self.events = {s: [] for s in folders}, []

    def mark(self):
        for store, folder in self.folders.items():
            self.sizes[store].append(measure(folder))
        new = []
        for i, ledger in enumerate(self.ledgers):
            new += [{k: e[k] for k in EVENT_FIELDS} for e in ledger.events[self.seen[i]:]]
            self.seen[i] = len(ledger.events)
        self.events.append(new)

    def result(self, **more):
        return {'sizes': self.sizes, 'events': self.events, **more}


def filler(size, line='The parties agree to the terms of this section as they are written here.\n'):
    return (line * (size // len(line) + 1))[:size]


def contract(work, clients, msa_bytes, sow_bytes):
    """Legal, the client page, Finance: invite, accept on the page, billing profile, invoice approved, payment matched."""
    folders = {'legal': work / 'legal', 'finance': work / 'finance'}
    use('legal-py')
    os.environ['LEGAL_SERVICE_TOKEN'] = 'test-legal-service-token-do-not-use-0123'
    import helpers as legal_helpers
    legal = legal_helpers.Harness(data_dir=str(folders['legal']))
    why = 'Founder approval (rehearsal): client documents as approved by the founder.'

    def approve(doc, version, digest):
        legal.ok(legal.apost(f'/legal/v1/documents/{doc}/versions/{version}/founder-approval', {
            'request_id': legal_helpers.rid('fap'), 'version_sha256': digest, 'rationale': why, 'founder_confirms': True}))
    legal.approve_rules()
    legal.ok(legal.apost('/legal/v1/register/CQ-19/founder-determination', {
        'request_id': legal_helpers.rid('fdt'), 'founder_confirms': True,
        'rationale': 'Founder determination (rehearsal): clients accept on the page by unticked boxes.'}))
    msa = legal.upload('client_msa', 'Master Services Agreement (rehearsal text)\n' + filler(msa_bytes), '1.0', 'zbm')
    approve('client_msa', '1.0', msa['sha256'])
    sow_text = 'Statement of Work for {{client_legal_name}}: fee {{fee_usd}} USD.\n' + filler(sow_bytes)
    template = legal.upload('sow_seo_audit', sow_text, '1.0', 'zbm', template_variables={
        'client_legal_name': {'type': 'string', 'max_length': 200}, 'fee_usd': {'type': 'string', 'max_length': 20}})
    approve('sow_seo_audit', '1.0', template['sha256'])
    transport, clock = legal.client._transport, legal.clock
    tokens = legal_helpers.SERVICE_TOKEN, legal_helpers.CALLERS['client_portal'], legal_helpers.CALLERS['finance_31']
    rid = legal_helpers.rid
    import clock as legal_clock

    use('finance-py')
    os.environ['FIN_SERVICE_TOKEN'] = 'test-fin-service-token-do-not-use-0123456'
    import helpers as fin_helpers
    from clients import HttpLegal
    import ports as fin_ports
    finance = fin_helpers.Harness(data_dir=str(folders['finance'])).ready()
    finance.svc.ports.legal = HttpLegal('http://testserver', tokens[0], tokens[2], transport=transport, timeout=5, now=clock.now)

    use('client-portal-py')
    sys.modules['clock'], sys.modules['ports'] = legal_clock, fin_ports  # imported by both at request time (contract_e2e_real.py)
    import helpers as page_helpers
    from app import PortalApp
    from legal_client import LegalClient
    ticks = page_helpers.Clock()
    page = PortalApp(page_helpers.settings(), LegalClient('http://testserver', tokens[0], tokens[1], transport=transport), monotonic=ticks)
    track = Track(folders, (legal.ledger, finance.ledger))
    track.mark()
    for n in range(1, clients + 1):
        client, company = f'rehearsal-{n:04d}', f'Rehearsal Client {n:04d} LLC'
        sow = legal.ok(legal.apost('/legal/v1/documents/sow_seo_audit/versions', {
            'request_id': rid('fill'), 'entity': 'zbm', 'party_ref': 'client:' + client,
            'variables': {'client_legal_name': company, 'fee_usd': '1500.00'}}), 201)
        approve('sow_seo_audit', sow['version'], sow['sha256'])
        refs = [{'doc_id': 'client_msa', 'version': '1.0', 'doc_sha256': msa['sha256']},
                {'doc_id': 'sow_seo_audit', 'version': sow['version'], 'doc_sha256': sow['sha256']}]
        link = legal.ok(legal.apost('/legal/v1/client-acceptance-invitations', {
            'request_id': rid('cinv'), 'party_ref': 'client:' + client, 'documents': refs, 'display': {
                'client_legal_name': company, 'notice_email': f'legal@{client}.example', 'contact_first_name': 'Pat',
                'sow_number': f'SOW-2026-{n:03d}', 'sow_title': 'SEO and AI Visibility Audit'}}), 201)
        ticks.t += 3700
        done = page_helpers.form_post(page, token=link['token'], fields={'company': company})
        if done.status != 200:
            raise RuntimeError('the client page refused the acceptance: %d' % done.status)
        held = {a['doc_id']: a['acceptance_id'] for a in legal.svc.acceptances.values() if a['party_ref'] == 'client:' + client}
        finance.ok(finance.put(f'/fin/v1/clients/{client}/billing-profile', {
            'request_id': fin_helpers.rid(), 'entity': 'zbm', 'payment_method': 'ach',
            'msa': {**refs[0], 'acceptance_id': held['client_msa']}}, andre=fin_helpers.ANDRE_TOKEN))
        invoice = finance.ok(finance.post('/fin/v1/invoices', {
            'request_id': fin_helpers.rid(), 'entity': 'zbm', 'client_id': client, 'kind': 'service',
            'lines': [{'line_code': 'creative_services', 'quantity': 1, 'unit_price': '1500.00'}], 'payment_methods': ['ach'],
            'legal_ref': {**refs[1], 'acceptance_id': held['sow_seo_audit']}}, caller='onboarding'), 201)['invoice']
        issued = finance.ok(finance.post(f"/fin/v1/invoices/{invoice['invoice_id']}/decision", {
            'request_id': fin_helpers.rid(), 'content_sha256': invoice['content_sha256'], 'decision': 'approve'},
            andre=fin_helpers.ANDRE_TOKEN))['invoice']
        if issued['status'] != 'issued':
            raise RuntimeError('Finance did not issue the invoice: ' + issued['status'])
        finance.receive('zbm', '1010', '1500.00', invoice['invoice_id'])
        track.mark()
    legal.svc.close()
    finance.svc.close()
    return track.result()


def compliance(work, clients):
    """Compliance: the seed approved, one activation ruling per client; then its own scheduler's controls, seven days of them."""
    use('compliance-py')
    os.environ['COMPLIANCE_SERVICE_TOKEN'] = 'test-compliance-service-token-do-not-use'
    import helpers
    from test_service_area_gate import activate  # the founder's sanctions record and the accepted agreement, then the ruling
    h = helpers.Harness(data_dir=str(work / 'compliance'))
    h.approve_seed()
    h.run_controls()  # the gate allows nobody before its own controls ran once
    track = Track({'compliance': work / 'compliance'}, (h.ledger,))
    track.mark()
    for n in range(1, clients + 1):
        ruling = activate(h, f'rehearsal-{n:04d}')
        if not ruling['allowed']:
            raise RuntimeError('Compliance did not allow the activation')
        track.mark()
    idle = Track({'compliance': work / 'compliance'}, (h.ledger,))
    idle.seen = list(track.seen)
    idle.mark()
    for _ in range(CONTROL_RUNS):
        h.clock.advance(seconds=CONTROL_INTERVAL_S)
        h.run_controls()
        idle.mark()
    h.svc.close()
    return track.result(idle=idle.result())


def seo(work, clients):
    """SEO: client record, site, Finance reference, one paid audit of two pages, one client report."""
    use('seo-py')
    import fixture_server
    import helpers
    from ports import Ports
    site = fixture_server.FixtureServer()
    fixture_server.install_site(site)
    names = {f'rehearsal-{n:04d}': f'client{n}.test' for n in range(1, clients + 1)}  # a domain belongs to one client only
    fixture_server.NAMES = (*fixture_server.NAMES, *names.values())
    site.routes.update({(name, path): (status, headers, page.replace(b'site.test', name.encode())) for name in names.values()
                        for (host, path), (status, headers, page) in list(site.routes.items()) if host == 'site.test'})
    (work / 'seo').mkdir(mode=0o700)
    ports = Ports.default()
    ports.fetcher = site.site_fetcher()
    try:
        h = helpers.Harness(work, data_dir=str(work / 'seo'), ports=ports)
        track = Track({'seo': work / 'seo'}, (h.ledger,))
        track.mark()
        for n in range(1, clients + 1):
            client = f'rehearsal-{n:04d}'
            h.tenant(client, domains=(names[client],))
            h.ok(h.post(f'/tenants/{client}/finance-client', {'request_id': helpers.rid(), 'finance_client_id': client}, andre=True))
            audit = h.ok(h.post(f'/tenants/{client}/audits', {
                'request_id': helpers.rid(), 'domain': names[client], 'scheme': 'http', 'paths': ['/', '/about'],
                'invoice_id': helpers.invoice_id(n)}, caller='dashboard', andre=True), 201)
            if audit['status'] != 'completed':
                raise RuntimeError('the audit did not complete: ' + audit['status'])
            h.ok(h.post(f"/tenants/{client}/audits/{audit['audit_id']}/client-report", {
                'request_id': helpers.rid(), 'format': 'html'}, caller='dashboard', andre=True))
            track.mark()
        h.svc.close()
    finally:
        site.close()
    return track.result()


def asks(work, _clients):
    """Finance of the lane under test: what one question of the audit desk ("is it paid, may I deliver?") writes, state by state."""
    use('finance-py')
    os.environ['FIN_SERVICE_TOKEN'] = 'test-fin-service-token-do-not-use-0123456'
    import helpers
    import test_audit_desk_status as t
    from test_stripe_incoming import TEST_KEY, TEST_WHSEC, make, _secret, SUCCESS, CANCEL
    folder = work / 'lane-finance'
    st = make({'FIN_STRIPE_INCOMING': '1', 'FIN_STRIPE_SECRET_KEY_FILE': _secret(work, 'sk', TEST_KEY), 'FIN_DATA_DIR': str(folder),
               'FIN_STRIPE_WEBHOOK_SECRET_FILE': _secret(work, 'wh', TEST_WHSEC), 'FIN_STRIPE_SUCCESS_URL': SUCCESS,
               'FIN_STRIPE_CANCEL_URL': CANCEL}, FIN_CARD_PREPAYMENTS='1')
    out = {}

    def stage(name, act, times=1):
        before, n = measure(folder)['bytes'], len(st.ledger.events)
        for _ in range(times):
            st.clock.advance(minutes=10)
            got = act()
        new = [{k: e[k] for k in EVENT_FIELDS} for e in st.ledger.events[n:]]
        out[name] = {'times': times, 'finance_bytes': measure(folder)['bytes'] - before, 'events': new}
        return got
    invoice = stage('draft and issue', lambda: t.issue(st, t.desk_draft(st)))
    ask = lambda: t.status(st, invoice['invoice_id'])  # noqa: E731
    page = stage('payment page', lambda: t.page(st, invoice))
    stage('ask: page open, not paid', ask, 6)
    payment = st.sim.pay(page['session_id'], method='us_bank_account', settle=False)
    stage('webhook: bank debit begun', lambda: t.completed(st, page))
    stage('ask: bank debit on its way', ask, 6)
    st.sim.succeed(payment)
    stage('webhook: paid', lambda: t.sent(st, 'checkout.session.async_payment_succeeded', {'id': page['session_id'], 'object': 'checkout.session'}))
    if stage('ask: paid', ask, 6)['deliver_ok'] is not True:
        raise RuntimeError('Finance does not say yes to a paid invoice')
    st.svc.close()
    return {'stages': out}


def ledger_form(e):
    return {'department': 'audit_desk', 'actor': 'audit_desk', **{k: e[k] for k in ('event_id', 'event_type', 'subject_id', 'payload_sha256', 'summary')}}


def desk(work, _clients):
    """The audit desk of the lane under test: one paid store audit from the order to the day it is at rest, looked at every ten
    minutes as the program does. The client pays after three days. Its neighbours are the desk's own test doubles."""
    use('audit-py')
    os.fsync = lambda fd: None  # a temp folder; only sizes are wanted
    import states as st
    from standins import World, order
    w = World(work / 'audit-desk')
    service = w.desk()
    job = service.take(order())
    began, days, asked, pay_from = w.clock.true, [], {}, None
    seen = questions = 0

    def close_day():
        nonlocal seen
        new = list(w.events.values())[seen:]
        seen += len(new)
        days.append({'state': service.book.jobs[job].state, 'folder': measure(w.folder), 'events': [ledger_form(e) for e in new]})
    while not service.book.jobs[job].at_rest and len(days) < 400:
        service.tick()
        state = service.book.jobs[job].state
        n = w.count.get('finance.status', 0)
        if n != questions:
            today = asked.setdefault(str(len(days)), {})
            today[state] = today.get(state, 0) + n - questions
            questions = n
        if state == st.PAYMENT and pay_from is None:
            pay_from = w.clock.true + dt.timedelta(days=3)
        if state != st.PAYMENT or w.clock.true >= pay_from:
            w.people(service, job)
        w.clock.advance(minutes=10)
        if w.clock.true - began >= dt.timedelta(days=len(days) + 1):
            close_day()
    if not service.book.jobs[job].at_rest or w.wrong:
        raise RuntimeError('the desk did not finish the job: %s %s' % (service.book.jobs[job].state, w.wrong))
    close_day()
    service.close()
    empty = World(work / 'idle-desk')
    service = empty.desk()
    service.tick()  # its first line is no beat
    before = len(empty.events)
    for _ in range(IDLE_DESK_DAYS * 144):
        empty.clock.advance(minutes=10)
        service.tick()
    service.close()
    return {'days': days, 'asked': asked, 'idle_days': IDLE_DESK_DAYS, 'idle_events': [ledger_form(e) for e in list(empty.events.values())[before:]]}


WORKERS = {'contract': contract, 'compliance': compliance, 'seo': seo}
LANE_WORKERS = {'asks': asks, 'desk': desk}


# --------------------------------------------------------------------------- the ledger
def line_bytes(event, seq):
    """The length of one line of ledger.jsonl: EventEntry (lib.rs) as serde_json writes it; the time has nine decimals at most."""
    entry = {'kind': 'event', 'seq': seq, **{k: event[k] for k in EVENT_FIELDS}, 'recorded_at': '2026-12-24T00:00:00.000000000Z',
             'prev_hash': '0' * 64, 'hash': '0' * 64}
    return len(json.dumps(entry, ensure_ascii=False, separators=(',', ':')).encode()) + 1


def calculated_ledger(stages):
    size, seq, out = 0, 0, []
    for events in stages:
        for e in events:
            size += line_bytes(e, seq)
            seq += 1
        # ledger.jsonl, its empty .lock and .head (at most 256 bytes: two counts and one hash)
        out.append({'bytes': size + 256, 'files': 3})
    return out


def real_ledger(stages, work, binary):
    """The real server on its own data directory: every event goes in through POST /ledger/events, and /ledger/verify must hold."""
    folder, port_file = work / 'ledger', work / 'ledger.port'
    folder.mkdir()
    token = hashlib.sha256(os.urandom(32)).hexdigest()
    env = {'PATH': os.environ['PATH'], 'LEDGER_SERVICE_TOKEN': token, 'LEDGER_PORT': '0', 'LEDGER_PORT_FILE': str(port_file),
           'LEDGER_LOG_PATH': str(folder / 'ledger.jsonl'), 'LEDGER_BIND_ADDR': '127.0.0.1'}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with (work / 'ledger.log').open('wb') as log:
        server = subprocess.Popen([binary], env=env, cwd=work, stdout=log, stderr=log)
    try:
        end = time.monotonic() + 20
        while not (port_file.exists() and port_file.read_text().strip()):
            if server.poll() is not None or time.monotonic() > end:
                raise RuntimeError('the ledger program did not start')
            time.sleep(0.05)
        base = 'http://127.0.0.1:' + port_file.read_text().strip().rsplit(':', 1)[-1]

        def ask(path, body=None):
            request = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(), headers={
                'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
            with opener.open(request, timeout=20) as answer:
                return json.loads(answer.read())
        out = []
        for events in stages:
            for e in events:
                ask('/ledger/events', e)
            out.append(measure(folder))
        if ask('/ledger/verify').get('valid') is not True:
            raise RuntimeError('the ledger does not verify')
        return out
    finally:
        server.terminate()
        server.wait(timeout=20)


# --------------------------------------------------------------------------- a client's life with the audit desk (two lanes)
def composed(work, take):
    """services/ of this checkout with some services taken from other commits, out of git, in the work folder; no worktree is touched."""
    def unpack(commit, path):
        packed = subprocess.run(['git', '-C', str(ROOT), 'archive', commit, path], check=True, capture_output=True).stdout
        subprocess.run(['tar', 'x', '-C', str(folder)], input=packed, check=True)
    folder, shas = work / 'taken', {}
    folder.mkdir()
    for name in ('legal-py', 'finance-py', 'client-portal-py', 'compliance-py', 'seo-py', 'audit-py'):
        if name in take:
            shas[name] = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', '--verify', take[name] + '^{commit}'], check=True, capture_output=True,
                                        text=True).stdout.strip()
        if name in take or name != 'audit-py':
            unpack(shas.get(name, 'HEAD'), 'services/' + name)
    return folder / 'services', shas


def weight(events):
    return sum(line_bytes(e, 10 ** 5) for e in events)  # six digits of seq, as a ledger of some months has


def life(asks_, desk_, idle_per_day, stage_bytes, start, cap, quiet):
    """Ledger bytes day by day. quiet: a question that learns nothing writes nothing (the change asked of the Finance lane)."""
    per_ask = {k: weight(v['events']) / v['times'] for k, v in asks_['stages'].items() if k.startswith('ask')}
    cost = {'PAYMENT': per_ask['ask: page open, not paid'], 'default': per_ask['ask: paid']}
    beats = weight(desk_['idle_events']) / desk_['idle_days']  # what the desk writes with no job at all
    job = [max(0, weight(d['events']) - beats) for d in desk_['days']]
    questions = [0 if quiet else sum(n * cost.get(s, cost['default']) for s, n in desk_['asked'].get(str(d), {}).items())
                 for d in range(len(job))]
    client = [a + b for a, b in zip(job, questions)]
    client[0] += stage_bytes + weight([e for k, v in asks_['stages'].items() if not k.startswith('ask') for e in v['events']])
    company = idle_per_day + beats

    def reaches(clients, limit):
        size, day = start, 0
        while size < limit and day < 3650:
            size += company + clients * (client[day] if day < len(client) else 0)
            day += 1
        return day if size >= limit else None

    def after_a_year(clients):
        """New clients spread evenly over the year."""
        total = start + 365 * company
        for n in range(clients):
            total += sum(client[:max(0, 365 - n * 365 // clients)])
        return round(total)
    return {'company_bytes_per_day': round(company), 'one_client_bytes_in_all': round(sum(client)),
            'of_which_questions': round(sum(questions)), 'questions_of_one_client': sum(sum(v.values()) for v in desk_['asked'].values()),
            'days_until_backup_refuses': {str(n): reaches(n, report.refused_from(cap)) for n in (0, 1, 3, 5, 10, 50)},
            'days_until_half': {str(n): reaches(n, report.act_from(cap)) for n in (0, 1, 3, 5, 10, 50)},
            'bytes_after_a_year': {str(n): after_a_year(n) for n in (1, 10, 50)}}


# --------------------------------------------------------------------------- the table and the limit
def first_at(sizes, limit, key):
    """(clients, how): the first count of clients whose size is at or over the limit: measured if reached, else projected from the
    largest growth of one following client. None: this number does not grow with clients."""
    for n, s in enumerate(sizes):
        if s[key] >= limit:
            return n, 'measured'
    steps = [b[key] - a[key] for a, b in zip(sizes[1:], sizes[2:])]
    step = max(steps, default=0)
    if step <= 0:
        return None, 'does not grow'
    return len(sizes) - 1 + math.ceil((limit - sizes[-1][key]) / step), 'projected'


def summary(sizes, origin, idle, idle_ledger, caps):
    clients = len(sizes['legal']) - 1
    per_year = YEAR_S // CONTROL_INTERVAL_S
    stores = {}
    for s in STORES:
        row, reach = sizes[s], {}
        for key, limit in (('bytes', caps[s]), ('files', FILE_LIMIT)):
            act = first_at(row, report.act_from(limit), key)
            stop = first_at(row, report.refused_from(limit), key)
            reach[key] = {'limit': limit, 'act_at_client': act[0], 'act_how': act[1],
                           'backup_refuses_at_client': stop[0], 'refuses_how': stop[1]}
        later = [b['bytes'] - a['bytes'] for a, b in zip(row[1:], row[2:])]
        stores[s] = {'origin': origin[s], 'before_any_client': row[0],
                     'first_client_bytes': row[1]['bytes'] - row[0]['bytes'], 'first_client_files': row[1]['files'] - row[0]['files'],
                     'following_client_bytes': {'least': min(later), 'most': max(later)} if later else None,
                     'following_client_files': max((b['files'] - a['files'] for a, b in zip(row[1:], row[2:])), default=0),
                     'after': {str(n): row[n] for n in sorted({*(n for n in SHOWN if n <= clients), clients})}, 'reach': reach}
    acts = [(r['act_at_client'], s, w) for s in STORES for w, r in stores[s]['reach'].items() if r['act_at_client'] is not None]
    stops = [(r['backup_refuses_at_client'], s, w) for s in STORES for w, r in stores[s]['reach'].items()
             if r['backup_refuses_at_client'] is not None]
    act, stop = min(acts), min(stops)
    runs = len(idle) - 1
    comp, led = ((x[-1]['bytes'] - x[0]['bytes']) / runs for x in (idle, idle_ledger))
    entries = {'compliance_store_bytes_per_year': round(comp * per_year), 'ledger_bytes_per_year': round(led * per_year),
               'days_until_backup_refuses': {'compliance': math.floor((report.refused_from(caps['compliance']) - idle[0]['bytes']) / comp / per_year * 365),
                                             'ledger': math.floor((report.refused_from(caps['ledger']) - idle_ledger[0]['bytes']) / led / per_year * 365)}
               if comp > 0 and led > 0 else None}
    return {'schema': 1, 'kind': 'REHEARSAL', 'production_measured': False, 'clients': clients, 'stores': stores,
            'limit': {'carried_with_margin': max(act[0] - 1, 0), 'act_store': act[1], 'act_reason': act[2],
                      'backup_refuses_at_client': stop[0], 'refuses_store': stop[1], 'refuses_reason': stop[2]},
            'scheduler_alone': {'runs_measured': runs, 'interval_seconds': CONTROL_INTERVAL_S, **entries}}


def over_budget(r):
    """Every number of this run that is above its budget, in words; [] when none is."""
    out = []
    for s, v in r['stores'].items():
        for key, got in (('bytes', v['following_client_bytes']['most']), ('files', v['following_client_files'])):
            for whom, wrote, budget in (('the company without a client holds', v['before_any_client'][key], EMPTY_BUDGET[s]),
                                        ('the first client writes', v['first_client_' + key], CLIENT_BUDGET[s]), ('one more client writes', got, CLIENT_BUDGET[s])):
                if wrote > budget[key]:
                    out.append(f'{s}: {whom} {wrote} {key}, the budget is {budget[key]}')
    for s, year in (('ledger', 'ledger_bytes_per_year'), ('compliance', 'compliance_store_bytes_per_year')):
        if (day := round(r['scheduler_alone'][year] / 365)) > DAY_BUDGET[s]:
            out.append(f'{s}: a day without a new client writes {day} bytes, the budget is {DAY_BUDGET[s]}')
    return out


NOT_MEASURED = (
    'SEO audits are switched off in the first sitting (D16): the SEO row is what the audit code writes once they are on; until then SEO writes less.',
    'Partner answers (sanctions list, rails, bank, mail), Stripe and the audited site are stand-ins; the site has two small pages.',
    'Not run: refunds, disputes, payouts, counsel memos, scheduled audits, the daily jobs of Finance, Legal and SEO.',
    'The other departments (Sales, Onboarding, Detection, Orchestrator, ...) also write ledger entries; they are not in these numbers.',
    'Free space of the production disks is not known here; the sitting measures it.')


def shown(r):
    out = ['REHEARSAL with made-up clients on this computer. Not production; numbers measured in production replace these.', '',
           *([f'services taken from other commits: {", ".join(f"{k} {v[:8]}" for k, v in r["taken"].items())}', ''] if r.get('taken') else []),
           'store       origin      no client yet      first client    each following client       ' +
           ''.join(f'after {n}'.ljust(20) for n in r['stores']['legal']['after'])]
    for s, v in r['stores'].items():
        later = v['following_client_bytes']
        out.append(s.ljust(12) + v['origin'].ljust(12) + f"{v['before_any_client']['bytes']:,} B".ljust(19)
                   + f"+{v['first_client_bytes']:,} B".ljust(16)
                   + (f"+{later['least']:,} to {later['most']:,} B" if later else 'not run').ljust(27)
                   + ''.join(f"{x['bytes']:,} B/{x['files']} f".ljust(20) for x in v['after'].values()))
    out += ['', 'at which client half of a limit is reached (act) and the backup refuses the store:']
    for s, v in r['stores'].items():
        for what, x in v['reach'].items():
            if x['act_at_client'] is None:
                out.append(f'  {s} {what}: does not grow with clients')
            else:
                out.append(f"  {s} {what} (limit {x['limit']:,}): act at {x['act_at_client']} ({x['act_how']}), "
                           f"backup refuses at {x['backup_refuses_at_client']} ({x['refuses_how']})")
    x, a = r['limit'], r['scheduler_alone']
    out += ['', f"LIMIT: {x['carried_with_margin']} client{'s' * (x['carried_with_margin'] != 1)} with a clear margin (below half of every limit). First to act on: {x['act_store']} "
            f"{x['act_reason']}. The backup refuses {x['refuses_store']} ({x['refuses_reason']}) at client {x['backup_refuses_at_client']}.",
            f"WITHOUT any new client, Compliance's own scheduler (every {a['interval_seconds']} s, {a['runs_measured']} runs measured) writes per year: "
            f"Compliance {a['compliance_store_bytes_per_year']:,} B, ledger {a['ledger_bytes_per_year']:,} B."]
    if a['days_until_backup_refuses']:
        d = a['days_until_backup_refuses']
        out.append(f"At that pace alone the backup refuses Compliance after {d['compliance']} days and the ledger after {d['ledger']} days, "
                   f"counted from the {r['clients']} clients of this run.")
    if 'audit_desk' in r:
        a = r['audit_desk']
        out += ['', 'WITH THE AUDIT DESK (ledger bytes CALCULATED). Ledger events per question to Finance: '
                + ', '.join(f"{k.removeprefix('ask: ')} {v:g}" for k, v in a['ledger_events_per_question'].items())]
        for name, x in (('as written today', a['ledger_as_written_today']),
                        ('if a question that learns nothing writes nothing', a['ledger_if_a_question_that_learns_nothing_writes_nothing'])):
            out += [f"  {name}: one client's life of {a['life_days']} days writes {x['one_client_bytes_in_all']:,} B ({x['questions_of_one_client']:,} "
                    f"questions, {x['of_which_questions']:,} B); the company alone {x['company_bytes_per_day']:,} B a day",
                    '    days until the backup refuses the ledger, by clients who start on day 0: '
                    + ', '.join(f'{n}: {v}' for n, v in x['days_until_backup_refuses'].items()),
                    '    ledger after a year, by clients spread over the year: ' + ', '.join(f'{n}: {v:,} B' for n, v in x['bytes_after_a_year'].items())]
        out.append(f"  the audit desk keeps a store of its own ({a['desk_store_in_no_backup_bytes']:,} B after this one client); it is in no backup.")
    return '\n'.join([*out, '', 'NOT MEASURED:', *('  - ' + n for n in NOT_MEASURED)])


def worker(name, work, services, *more):
    env = {'PATH': os.environ['PATH'], 'HOME': str(work), 'TMPDIR': str(work), 'PYTHONDONTWRITEBYTECODE': '1'}
    run = subprocess.run([sys.executable, '-B', __file__, '--worker', name, '--work', str(work), '--services', str(services), *more],
                         env=env, cwd=work, capture_output=True, text=True)
    if run.returncode:
        raise RuntimeError(name + ' did not finish:\n' + run.stderr[-3000:])
    return json.loads((work / (name + '.json')).read_text())


def rehearse(clients, msa_bytes, sow_bytes, ledger_bin=None, take=None):
    work = Path(tempfile.mkdtemp(prefix='capacity-rehearsal-'))
    try:
        services, shas = composed(work, take) if take else (SERVICES, {})
        parts = {name: worker(name, work, services, '--clients', str(clients), '--msa-bytes', str(msa_bytes), '--sow-bytes', str(sow_bytes))
                 for name in WORKERS}
        idle = parts['compliance']['idle']
        stages = [[e for p in parts.values() for e in p['events'][n]] for n in range(clients + 1)]
        # the scheduler's runs follow the last client on the same ledger
        everything = stages + idle['events'][1:]
        ledger = real_ledger(everything, work, ledger_bin) if ledger_bin else calculated_ledger(everything)
        sizes = {'ledger': ledger[:clients + 1], **{s: v for p in parts.values() for s, v in p['sizes'].items()}}
        origin = {**dict.fromkeys(STORES, 'measured'), 'ledger': 'measured' if ledger_bin else 'CALCULATED'}
        caps = json.loads(PROFILE.read_text())['policy']['sources']
        result = summary(sizes, origin, idle['sizes']['compliance'], ledger[clients:], caps)
        result['taken'] = shas
        if {'finance-py', 'audit-py'} <= set(shas):
            a, d = worker('asks', work, services), worker('desk', work, services)
            per_day = result['scheduler_alone']['ledger_bytes_per_year'] / 365
            row = [x['bytes'] for x in sizes['ledger']]
            more = (a, d, per_day, (row[-1] - row[0]) / clients, row[0], caps['ledger'])
            result['audit_desk'] = {'ledger_as_written_today': life(*more, quiet=False),
                                    'ledger_if_a_question_that_learns_nothing_writes_nothing': life(*more, quiet=True),
                                    'ledger_events_per_question': {k: len(v['events']) / v['times'] for k, v in a['stages'].items() if k.startswith('ask')},
                                    'desk_store_in_no_backup_bytes': d['days'][-1]['folder']['bytes'], 'life_days': len(d['days'])}
        return result
    finally:
        shutil.rmtree(work)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--clients', type=int, default=50)
    p.add_argument('--msa-bytes', type=int, default=24576, help='size of the master agreement (an assumption, stored once)')
    p.add_argument('--sow-bytes', type=int, default=8192, help='size of one statement of work (an assumption, stored per client)')
    p.add_argument('--take', action='append', default=[], metavar='SERVICE=REF', help='run this service as it is at that commit (legal-py=<sha>); with '
                   'finance-py and audit-py both taken, a client\'s life with the audit desk is added')
    p.add_argument('--check', action='store_true', help='exit 1 when the empty company, the first client, a following one or a day writes more than its budget')
    p.add_argument('--json', action='store_true')
    p.add_argument('--worker', choices=[*WORKERS, *LANE_WORKERS], help=argparse.SUPPRESS)
    p.add_argument('--services', type=Path, help=argparse.SUPPRESS)
    p.add_argument('--work', type=Path, help=argparse.SUPPRESS)
    a = p.parse_args()
    if not 1 <= a.clients <= 500:
        p.error('--clients: 1 to 500')
    if a.check and a.clients < 3:
        p.error('--check compares following clients: at least 3')
    if a.worker:
        global SERVICES
        SERVICES = a.services or SERVICES
        no_network()
        more = (a.msa_bytes, a.sow_bytes) if a.worker == 'contract' else ()
        (a.work / (a.worker + '.json')).write_text(json.dumps({**WORKERS, **LANE_WORKERS}[a.worker](a.work, a.clients, *more)))
        return 0
    result = rehearse(a.clients, a.msa_bytes, a.sow_bytes, os.environ.get('LEDGER_BIN'), dict(x.split('=', 1) for x in a.take))
    result['assumed'] = {'msa_bytes': a.msa_bytes, 'sow_bytes': a.sow_bytes, 'measured_at': dt.datetime.now(dt.timezone.utc).isoformat()}
    print(json.dumps(result, indent=1) if a.json else shown(result))
    over = over_budget(result) if a.check else []
    for line in over:
        print('OVER BUDGET ' + line, file=sys.stderr)
    return 1 if over else 0


if __name__ == '__main__':
    raise SystemExit(main())
