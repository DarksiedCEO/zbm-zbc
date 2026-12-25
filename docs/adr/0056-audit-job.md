# ADR 0056: The audit job (`services/audit-py`)

Status: proposed (Dec 24 2026, second round). On stand-ins. Not registered in CI, not deployed, not in force.

## Context
A paid audit (store audit or site audit) passes through eight services: Legal, Compliance, Finance, detection, the orchestrator, SEO,
the portal and mail. Each has its own gate. Nothing carries one order from the first gate to the last.

## Decision
A small private service keeps one record per order and moves it through a fixed list of states. It asks the existing gates and never
approves, pays, refunds or signs.

1. **One table.** 13 states, 5 ends, 18 events: `src/states.py`. Every pair has a written answer (move, hold, stay, refuse). The worker
   acts by this table only, and the log refuses a move that is not in it.
2. **Write down before you act.** `src/journal.py`: the exact line is fsynced aside, the move and the line's anchor go to the ledger, then
   the line goes into the log, then the state changes. The ledger refuses other content under an id it holds, so a second writer or an
   old disk cannot write a different history. A line that was set aside is always completed.
3. **The gate is read in the same look as the effect.** Money and ALLOW are read before every step. An event only causes a look.
4. **Three answers.** yes, no (`No`), no answer (`Silent`), and `NotYet` when a person must act first (`src/ports.py`). No answer is
   retried with the same key and the same saved bytes. A no stands until Andre says `continue`.
5. **Andre's seven acts:** `continue`, `stop`, `close`, `release`, `reject`, `correct_address`, `seen`, each with his own token for this service.
   Each names the move, its own number from the screen, and its object: the report's sha256, the hold, or the finding. The last act sent
   again is already recorded; an act that was overtaken is dead. `continue` asks again and does not replace a gate. His token is never
   sent anywhere. `stop` takes hold at once, whoever is silent; a second one changes nothing (point 27).
6. **Money seen is for ever**, and Finance's `deliver_ok` is the only yes. An ended job is asked once a day until the money is settled;
   what moved after the end is told to Andre each day until he has seen it.
7. **Private data is in files that can be deleted.** The log and the ledger carry ids, codes, hashes and times. On the keeping day
   (90 days) all of it goes but the released report; that goes when Finance says `settled`, at the latest 180 days after the last money
   movement (`src/settings.py`; the numbers are Andre's decision).
8. **A time counts only while two sources agree** (`src/clock.py`): the wall clock, and the ledger's last fresh time plus a clock that only
   counts forward. Otherwise nothing that needs a time happens. Order is the record's number.
9. **One truth.** A link is live if and only if the log says so (`src/links.py`). The kept files are compared with the log at each start and
   each hour. A deed is on record after a look from outside: the page passes the portal's own check (`src/report_page.py`, the same bytes
   in both services), the link in the mail opens, the folder is empty.
10. **One gate before every record** (`Journal.commit`): a line set aside is completed first, then the number of Andre's and the client's
    words is compared with what the look saw.
11. **No wait without an end that a person sees** (`src/ways_out.py`). `health` is red when nothing lands in the log for 90 minutes when
    a due look waits for 10, or when no look comes to its end for 10. In an outage a silent neighbour is asked once in a round. Only the
    standing worker asks for a restart (`restart: true`); every other red is for a person: a new process would find the same outage.
12. **The payment link** (`src/pay_link.py`). The client gets one link of ours, with the same life rule as in 9: it works while the job
    is in PAYMENT, not stopped or cancelled, no money was seen and the address is unchanged. Mails go out on day 0, 1, 3 and 7. Opening
    the link asks nobody. Only the button on the portal's page asks: a look of its own, under a lock per job, with the gates and Finance's
    answer of that moment. Finance keeps one open page per invoice; the request's number goes up only when the page before has ended. The
    address of a payment page is handed out and never kept. Routes: `src/pay_desk.py`; pages: client-portal-py `src/pay.py`.
    Finance's return address after a payment (`FIN_STRIPE_SUCCESS_URL` and `FIN_STRIPE_CANCEL_URL`) is the portal's `/pay/back`, which
    has no token and claims nothing. Two kinds of mail, `payment_page` (the first) and `reminder_payment`, both `{to, kind, token}`: the
    mail service builds `https://<portal>/pay/<token>`; there is no `url`.
    A press that finds or may bring money makes the looks frequent for some hours; an opening does not.
13. **No money for an order that is over** (`pay_link.close_if_over`). When Finance's status says that a page is open and the job is on its
    way to an end or at one (Andre's stop, the client's cancel, the deadline), under the kill switch, or no longer allowed, Finance is
    asked to close every page of the invoice: a call with intent and answer. `closed`, `paid` and `being_paid` are answers; anything else
    is "not sure", which is asked again and never read as closed. What was paid in the last moment goes to REFUND_DUE, or waits with the
    job under the kill switch. The switch is compared at every tick; the deadline has a look of its own. The link itself stays: when the
    switch is set back, the next press makes a new page. Finance gives every page 23 hours (`CHECKOUT_TTL`) and takes no other time.
14. **An invoice that had a page and was not paid** is voided at Finance only by Andre and only with `close_pages` (ADR 0061, a draft until
    he approves it by name). The job does not wait for it: it ends as CLOSED_UNPAID once the page has
    ended; `view` says under `left` that the invoice is still issued and that this is Andre's. Money that arrives later is a finding.
15. **Finance over the network** (`src/net_finance.py`). Its reason codes are in three groups: it ends by itself, Andre sets something, it
    stands until his `continue`. A refusal in words only and a code nobody knows are never read as a no about money. A press that got no
    page for an hour is told to Andre. While a second payment is on its way beside the price (`second_payment_on_its_way`) the audit does
    not start: it fails, or it arrives and Andre refunds it. `tests/test_19_finance.py` runs the job against finance-py's real app.
16. **No invoice before a dry run** (`before_money.are_we_ready`). Before each new invoice the orchestrator is asked, never from memory,
    whether a scan would run through (`POST /revenue-recovery/dry-run`, there off by default). It asks its ledger and every check with its
    own signature, tokens and addresses, reads no store and writes nothing. Each fault is ours: a hold, Andre hears each once by its name,
    the client hears nothing and his days do not run. A silent ledger or detection is a silence. Not proven by it: that the
    ledger token may also write, and that `/stores/snapshot` is open to the orchestrator.
17. **The store is measured once more at the button** (`src/at_the_button.py`), before Finance is asked for a page, and the
    dry run of 16 is asked before that; both share 20 seconds. A store that cannot be audited, a right that is missing and a known fault
    of ours (also a rule of ours that is over) get no page, and one that is still open is closed: at the press, or by the next look when
    the closing got no answer. A silence, or a read that waits for its turn, makes no page and closes none. Who paid in the last moment
    is told that, not the refusal. The first press that finds a yes makes a new page; an answer counts for ten minutes.
    Detection measures one store 24 times a day. So a press asks it the first 4 times of a day at once, up to 8 every ten minutes, then
    every three hours; in between its last answer of the day counts, while all that is ours is asked anew (red team, SIP-3).
18. **A known fault of ours in the payment step is a hold too:** the client's 14 days and the reminders stand still, and it is asked again
    hourly (a used-up budget: every six hours) or when Andre says `continue`. While any payment page is open, the worker asks the dry run
    once in ten minutes for all of them together (`at_the_button.Watch`); a known fault is recorded in each of their jobs and closes the
    page. A silence does nothing, and the stores are not measured there.
19. **One place knows whether we are ready for money** (`src/before_money.py`, `are_we_ready`): the dry run of 16, the two return addresses
    at Stripe and whether Stripe's events reach Finance (`GET /fin/v1/audit-desk/money-setup`), and whether the portal opens our links. It is
    asked before each new invoice, at the button (without the portal: he has just come through it), every ten minutes for all open pages,
    and hourly while an order is held for one of its faults. No event yet (`never`) is no fault; `silent` counts from one hour after a page
    ended, `refused` from five minutes. A 404 or 503 that the portal or the orchestrator did not write itself is a silence.
    The portal's proof is the whole round: a link of the desk's own is opened as a report, as a payment page and at the button, and the
    desk's answer has to come back each time; the page after Stripe has to be there too. Stripe's test keys (`livemode: false`) are a
    fault, except in a sandbox that says so (`AUDIT_STRIPE_TEST=1`).
20. **A mail that needs no record** (`src/without_ledger.py`). When nothing can be written for an hour (the ledger is silent, the disk does
    not take the log, the time is not sure) Andre gets one mail, under a key made of the last record; afterwards one record says how long it was.
    A restart before the hour is over begins the hour anew.
21. **A limit is for the whole call** (`src/net.py`): name, line, headers and body together, held from outside. Silence is not a try: it
    is asked again with growing gaps for as long as it takes, Andre hears after an hour which service it is, and when it is back. A
    "wait your turn" that lasts an hour is told the same way and stops the client's days. A client who got no payment page for an hour is
    told to Andre whatever page he had before. Before each new try of a draft Finance is asked under the same request id whether the invoice exists.
22. **The emergency switch never fails in silence** (`src/stop_switch.py`): a word in `STOP` that is no order of this desk stops every
    order, and Andre and `health` say so. It is read again right before every call with an effect; only the closing of a page goes on.
23. **Three lanes** (`AuditDesk.beside`, `src/rounds.py`): what protects money never waits behind a store read. The quick lane has the
    gates, stop, cancel, the switch, day 14, the closing of pages and the mails; the long lane the stores, scans and reports; the third the
    question of 19 for open pages. One order is in one lane at a time (`Book.lock_of`), and every record goes through the same gate as before.
    So a word about an order whose own read runs is taken when that step ends (at most about four minutes). `health` watches each lane.
24. **A paid read comes to its end.** At most two stores are read at a time, who paid first before the others; one that waits for something
    else keeps nobody waiting. When the sum of what detection says is left passes a day, Andre hears it then (`AUDIT_QUEUE_IS_LONG`).
25. **The same unexpected error in three looks of one order** is a hold that Andre is told of (`LOOK_FAILS`), and ends with the first look that
    works. NaN, Infinity and 1e999 in any answer make it unreadable. The tidying of the disk holds the journal's lock, so it never takes the
    file of an order that is being taken; an order whose file is gone is a hold (`ORDER_FILE_GONE`).
26. **A sentence about money comes from Finance, at the moment it is said** (`src/money_line.py`). One function turns Finance's status of now
    into one word, and one table has the sentence for it. The same word decides `REFUND_IS_DUE`. "Refund him" is said only when the order
    is over without a report, Compliance allows the client and the money is here, free and at rest. No text of a cause, an act or a
    state speaks of money; a test forbids the words there. Finance silent: "nothing is certain".
27. **A stop is one stop.** On a stopped order it says so and changes nothing. `close` is its own act and event, only in CLOSING and
    REFUND_DUE: with a reason, and with the price typed while something of the client is here, on its way, or not known.
28. **A mail to Andre is true when it goes** (`src/tell_andre.py`). Before every try each order in it is looked at again. Its facts are in
    its record. The same facts go under the same key; other facts end that number, and the next mail has its own key.
29. **A cause stands in the log** (`alert`, `cleared`, `lifted`, `heard`, `moved`), not in memory and not by the day. One unbroken cause is
    one mail. When it comes back, or is about another thing (another report, another movement of money), it is a new one. Whatever money
    events do to an order is told. A cause nobody has words for is mailed by its bare name.
30. **What was written down first counts first:** a client's cancel recorded before any money was seen sends the money back, whichever of
    the two a look finds first.
31. **The client who paid hears what concerns him:** what to do when only he can end the wait (after 1, 3, 7, 14, 30 days), and that his
    audit is stopped once his refund is due. "Nothing you need to do" is said only when that is so.
32. **The report's own word** (`X-Report-Complete`: yes, partly, no) is kept and shown before the release. A report that could judge
    nothing goes out only by an act of its own. The tool releases only the report that was saved with it.
33. **The link once more:** when it has ended and the report is still kept, Andre can give a new one. It lives 30 days, and not longer than
    the report is kept; the 90 days are not counted anew.
34. **After a restore with a ledger of the same night** an audit that may have been run is asked about before it runs again, however late the
    payment settles. It ends with Andre's word, or with a payment page that this log gave.

## Wiring in this version
`open_desk` (`src/assemble.py`) opens one data folder in one process: `KeptFiles` (real), `PortalDesk` (the portal's
three routes, an ASGI app to mount in the same process) and `AuditDesk` (`src/desk.py`: `take`, `cancel`, `act`,
`correct_address`, `nudge`, `tick`, `view`, `health`).
`AuditDesk` opens the log and the lock (`store.py`), checks the log against the ledger (`journal.py`), rebuilds the jobs (`book.py`) and
runs `Worker` (`worker.py`), which calls the neighbours in `ports.py` through the two audits in `plugs.py` and the local parts in
`local_parts.py`. The neighbours over the network are stand-ins in the tests.

**Not there yet:** HTTP routes, a clock thread, a config, real clients for the eight neighbours and the ledger, sending the alerts
(they are recorded only), the notice to a paid client who waits 7 days, the outside watcher,
the backup of the sixth data folder. A store read or a scan can happen twice after a crash; that is accepted.

## Consequences
One process per data folder, with the three lanes of 23. If the ledger does not answer, nothing moves (20). If a provider does not answer
for an hour, the job holds and goes on by itself when it answers.
