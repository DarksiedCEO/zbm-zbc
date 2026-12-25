"""What Andre reads. He gets these mails on his phone and reads no code: for each cause a subject, what happened, what
he has to do (or that it goes on by itself, and by when), and what happens if he does nothing. The code word stands at
the end in brackets, for us.

A cause is looked up by its detail first: "ACCESS_REFUSED" says little, "CONNECTIONS_NOT_CONFIGURED" says all. A test
walks every cause that this service can owe him and is red when one has no words here."""

from __future__ import annotations

from typing import NamedTuple


class Plain(NamedTuple):
    subject: str
    happened: str
    do: str
    otherwise: str


ITSELF = "You have nothing to do."
WAITS = "the order waits. Nothing is lost and nobody is charged."
PAID_WAITS = "the client has paid and waits for his report. After a week he gets one mail that it takes longer."
NO_INVOICE = "no audit gets an invoice or a payment page, and nobody is charged for one."
CLOSES = "the order closes by itself on day 14, and nobody is charged."

WORDS: dict[str, Plain] = {
    # ---- before the money
    "CONTRACT_IS_AWAITED": Plain(
        "A new audit order waits for the client's agreement",
        "A client ordered an audit and has not accepted the documents yet.",
        "If he has no link to them yet, send him one. Otherwise he is reminded on day 3 and day 7.",
        CLOSES,
    ),
    "CONTRACT_DOES_NOT_FIT": Plain(
        "An accepted contract does not fit its order",
        "What the client accepted is not what he ordered: the price, the product or the version is another one.",
        "Look at the order and the contract, and have the right one accepted.",
        WAITS,
    ),
    "NOT_ALLOWED": Plain(
        "Compliance does not allow a client",
        "Compliance has not allowed this client, or has taken its yes back.",
        "Look at the client in Compliance. When it says yes, the order goes on by itself.",
        "nothing goes out for this client, and the order waits.",
    ),
    "OUR_RULE_IS_OVER": Plain(
        "Every client waits: one of our own rules in Compliance is over",
        "The last day of one of our rules has passed. No client did anything, and none of them hears of it.",
        "Renew it: step H of the runbook, about ten minutes. Then every waiting order goes on by itself.",
        "every order waits. A payment that Finance holds already does not go on by itself: release it there.",
    ),
    "OUR_RULE_ENDS_SOON": Plain(
        "One of our own rules in Compliance ends soon",
        "The end is near for one of our rules. Its last day ends for us at 4 or 5 in the afternoon, Los Angeles time.",
        "Renew it before that: step H of the runbook, about ten minutes.",
        "from then on every order waits, for every client.",
    ),
    "ACCESS_REFUSED": Plain(
        "A client's store or site cannot be used as it is set up",
        "We are connected to something for this client that does not fit his order.",
        "Have the connection checked, then let the order go on.",
        WAITS,
    ),
    "CONNECTIONS_NOT_CONFIGURED": Plain(
        "Our own setup is missing: no store can be read",
        "The list of store connections is not set up on our side. This is our fault, not the client's.",
        "Have the list set up. The client hears nothing of it, and his days do not count meanwhile.",
        "no store audit can go on, for any client.",
    ),
    "AUDIT_CHECKS_OFF": Plain(
        "Our own setup is missing: checks of the audit are switched off",
        "Without them there is no report, so we do not begin to read. This is our fault, not the client's.",
        "Have the payment check and the catalog reading switched on. The client hears nothing of it.",
        "no client can pay for a store audit, and who has paid waits for his report.",
    ),
    "ORCHESTRATOR_REFUSED": Plain(
        "Our own setup is wrong: the scanner does not know the audit desk",
        "The token that the desk shows to the scanner is not the right one. This is our fault, not the client's.",
        "Have the same token set at both.",
        NO_INVOICE,
    ),
    "ORCHESTRATOR_NOT_BY_THE_EDGE": Plain(
        "Our own setup is wrong: the audit desk calls the scanner at the wrong address",
        "The scanner only answers at its public address, and the desk calls it at an inner one.",
        "Have the scanner's public address set at the desk.",
        NO_INVOICE,
    ),
    "DRY_RUN_OFF": Plain(
        "Our own setup is missing: the scanner's test is switched off",
        "Before each invoice and each payment we test whether a scan would run through. The scanner does not offer that test.",
        "Have the test switched on at the scanner.",
        NO_INVOICE,
    ),
    "PORTAL_PAGES_OFF": Plain(
        "Our own setup is missing: the portal has no report page and no payment page",
        "A client would have got a link to pay and to read his report, and found nothing behind it.",
        "Have the portal's three settings for the audit desk set.",
        NO_INVOICE,
    ),
    "PORTAL_LINK_KEY_DIFFERS": Plain(
        "Our own setup is wrong: the portal does not accept our links",
        "The portal and the audit desk hold different keys. Every link we send would have shown an error page.",
        "Have the same link key set at both.",
        NO_INVOICE,
    ),
    "PORTAL_CANNOT_ASK_THE_DESK": Plain(
        "Our own setup is wrong: the portal does not reach the audit desk",
        "The portal knows our links and cannot ask the desk what is behind them. Its address or token is wrong.",
        "Have the desk's address and token set at the portal.",
        NO_INVOICE,
    ),
    "STRIPE_IS_OFF": Plain(
        "Our own setup is missing: Finance has no connection to Stripe",
        "Without it no client can pay by card or bank on our page.",
        "Have it switched on at Finance.",
        NO_INVOICE,
    ),
    "STRIPE_RETURN_ADDRESS_WRONG": Plain(
        "Our own setup is wrong: Stripe would send clients back to the wrong page",
        "After he has paid, a client would have landed on another page than ours, or on an error.",
        "Have both return addresses at Finance set to the portal's page.",
        NO_INVOICE,
    ),
    "STRIPE_EVENTS_REFUSED": Plain(
        "Our own setup is wrong: Finance does not accept what Stripe reports",
        "Stripe reports each payment to us, signed with a secret. Finance holds another secret and refuses the reports.",
        "Have the secret of our endpoint at Stripe set at Finance, then send the last report again from Stripe.",
        NO_INVOICE,
    ),
    "STRIPE_EVENTS_SILENT": Plain(
        "Our own setup is wrong: nothing that Stripe reports reaches us",
        "A payment page ended more than an hour ago, and Stripe's report about it never came.",
        "Have our endpoint at Stripe checked, then send the last report again from there.",
        NO_INVOICE,
    ),
    "LEDGER_REFUSED": Plain(
        "Our own setup is wrong: the ledger does not know the scanner",
        "The scanner's token for the ledger is not the right one. A paid scan would have failed.",
        "Have the ledger's token set at the scanner.",
        NO_INVOICE,
    ),
    "LEDGER_ROUTE_REFUSED": Plain(
        "Our own setup is wrong: the scanner has no right to use the ledger",
        "The ledger knows the scanner and does not let it in. A paid scan would have failed.",
        "Have the scanner's rights at the ledger set.",
        NO_INVOICE,
    ),
    "LEDGER_BROKEN": Plain(
        "The ledger says that its own records do not fit together",
        "The chain of its records is broken, so no scan may write to it.",
        "Have it looked at today. This is more than a wrong setting.",
        NO_INVOICE,
    ),
    "LEDGER_UNREADABLE": Plain(
        "Our own setup is wrong: the scanner does not reach the ledger",
        "What answers at the ledger's address does not answer like the ledger.",
        "Have the ledger's address at the scanner checked.",
        NO_INVOICE,
    ),
    "DETECTION_REFUSED": Plain(
        "Our own setup is wrong: the scanner's signature is refused",
        "The scanner signs with a key that the checks do not accept. A paid scan would have failed.",
        "Have the same key set at the scanner and at detection.",
        NO_INVOICE,
    ),
    "DETECTION_ROUTE_REFUSED": Plain(
        "Our own setup is wrong: a check of the audit is closed to the scanner",
        "The scanner is known, and one of the checks does not let it in. A paid scan would have failed.",
        "Have it looked at: detection is probably an older version than the scanner.",
        NO_INVOICE,
    ),
    "DETECTION_UNREADABLE": Plain(
        "Our own setup is wrong: the scanner and the checks do not understand each other",
        "One of the checks gave an answer that the scanner cannot use. A paid scan would have failed.",
        "Have it looked at: the two are probably of different versions.",
        NO_INVOICE,
    ),
    "PAYMENT_METHODS_REFUSED": Plain(
        "A client's key does not let us read how an order was paid",
        "Without that right we can give no amount in the report.",
        "Ask the client for a key with all the read rights on our list. He is reminded, too.",
        CLOSES,
    ),
    "NOT_CONNECTED": Plain(
        "A client's store is not connected",
        "We have no connection to this client's store.",
        "Have his connection registered again.",
        WAITS,
    ),
    "STORE_CANNOT_BE_READ/MORE_ORDERS_THAN_LIMIT": Plain(
        "A client's store is too large for our audit: the order was closed, nothing was charged",
        "We counted the orders before the invoice. The store has more than we can read.",
        "You have nothing to do. The client got a mail that says so.",
        "the order stays closed.",
    ),
    "STORE_CANNOT_BE_READ/MORE_POINTS_THAN_LIMIT": Plain(
        "A client's store is too large for our audit: the order was closed, nothing was charged",
        "We counted the orders before the invoice. Shopify would not let us read so many.",
        "You have nothing to do. The client got a mail that says so.",
        "the order stays closed.",
    ),
    "STORE_CANNOT_BE_READ/MORE_TIME_THAN_LIMIT": Plain(
        "A client's store is too large for our audit: the order was closed, nothing was charged",
        "We counted the orders before the invoice. Reading them would take longer than a report stays true.",
        "You have nothing to do. The client got a mail that says so.",
        "the order stays closed.",
    ),
    "STORE_CANNOT_BE_READ/STORE_QUERY_TOO_COSTLY": Plain(
        "A client's store is too large for our audit: the order was closed, nothing was charged",
        "Shopify does not let us read even one order of this store at a time.",
        "You have nothing to do. The client got a mail that says so.",
        "the order stays closed.",
    ),
    "STORE_CANNOT_BE_READ/STORE_CURRENCY_UNSUPPORTED": Plain(
        "A client's store does not sell in US dollars: the order was closed, nothing was charged",
        "Our audit works in US dollars only. We found it out before the invoice.",
        "You have nothing to do. The client got a mail that says so.",
        "the order stays closed.",
    ),
    "STORE_CANNOT_BE_READ": Plain(
        "A client's store cannot be audited: the order was closed, nothing was charged",
        "We checked the store before the invoice. It is too large for us, or it does not sell in US dollars.",
        "You have nothing to do. The client got a mail that says so.",
        "the order stays closed.",
    ),
    "REFUSAL_NOT_SENT": Plain(
        "A client was not told that we cannot audit his store",
        "His order was closed and nothing was charged, but our mail to him was refused.",
        "Tell him yourself, by phone or another address.",
        "he does not know why nothing happens.",
    ),
    "COUNT_NOT_EXACT": Plain(
        "We cannot say yet how large a client's store is",
        "Shopify gave no exact number of orders, so no invoice or payment page is made.",
        "You have nothing to do now: we ask again every hour.",
        WAITS,
    ),
    "SITE_CANNOT_BE_READ": Plain(
        "A client's site is too large for our audit: the order was closed, nothing was charged",
        "We looked at the site before the invoice. It names more pages than one of our crawls reads.",
        "You have nothing to do. The client got a mail that says so.",
        "the order stays closed.",
    ),
    "SITE_REFUSAL_NOT_SENT": Plain(
        "A client was not told that we cannot audit his site",
        "His order was closed and nothing was charged, but our mail to him was refused.",
        "Tell him yourself, by phone or another address.",
        "he does not know why nothing happens.",
    ),
    "SITE_REFUSED_AT_PAYMENT": Plain(
        "A client wanted to pay, and we cannot audit his site any more",
        "We looked at the site once more when he pressed the button. He got no payment page and was not charged by us.",
        "Stop the order and void its invoice in Finance. Or wait: if he presses again, we look again.",
        CLOSES,
    ),
    "SITE_NOT_CHECKED_AT_PAYMENT": Plain(
        "A client wanted to pay, and we could not look at his site",
        "Our SEO service did not answer in time, so he got no payment page. He was asked to try again.",
        "Nothing, if it was once. If it goes on, have that service looked at.",
        "he can try again at any time until day 14.",
    ),
    "SITE_REFUSES_US": Plain(
        "A client's site turns our crawler away",
        "The site answers, but not to our crawler. He is asked by mail to let it in.",
        "Nothing now. We try again every six hours.",
        CLOSES,
    ),
    "SITE_ROBOTS_KEEPS_US_OUT": Plain(
        "A client's site tells crawlers to stay out",
        "A file on the site forbids our crawler the home page. He is asked by mail to let it in.",
        "Nothing now. We try again every six hours.",
        CLOSES,
    ),
    "SITE_DOES_NOT_ANSWER": Plain(
        "A client's site does not answer",
        "We could not reach the site. That says nothing about its size, so there is no invoice.",
        "Nothing now. We try again, and he is reminded.",
        CLOSES,
    ),
    "SITE_LEADS_ELSEWHERE": Plain(
        "The address in a site order leads to another site",
        "Whoever opens the address lands on another site. We audit only the site that was ordered.",
        "Ask the client which address is right. Then stop this order and enter a new one.",
        WAITS,
    ),
    "SITE_NOT_THIS_CLIENTS": Plain(
        "A site in an order belongs to another client in our books",
        "The SEO department has this site under another client.",
        "Find out whose it is, and correct it there. Then let the order go on.",
        WAITS,
    ),
    "SITE_NOT_SET_UP": Plain(
        "A client who ordered a site audit is not set up in the SEO department",
        "The client, the site or his number at Finance is missing there.",
        "Have him set up there with this site. The order then goes on by itself.",
        WAITS,
    ),
    "SITE_AUDITS_OFF": Plain(
        "Site audits are switched off in the SEO department",
        "The switch that lets our crawls in is off. This is our side, not the client's.",
        "Switch it on there when you want site audits to be sold.",
        "no site audit gets an invoice, and who has paid waits for his report.",
    ),
    "CRAWLER_NOT_SEEN": Plain(
        "Our crawler has not asked for work",
        "The SEO department has not heard from our crawler for more than an hour, so a paid audit would not begin.",
        "Have the crawler looked at.",
        "no site audit gets an invoice, and who has paid waits for his report.",
    ),
    "FINANCE_NOT_CONFIGURED": Plain(
        "The SEO department cannot ask Finance",
        "Its settings for Finance are missing, so it cannot see that an audit was paid.",
        "Have them set.",
        "no site audit gets an invoice, and who has paid waits for his report.",
    ),
    "COMPLIANCE_NOT_CONFIGURED": Plain(
        "The SEO department cannot ask Compliance",
        "Its settings for Compliance are missing, so it cannot see that a client is allowed.",
        "Have them set.",
        "no site audit gets an invoice, and who has paid waits for his report.",
    ),
    "CRAWL_TOO_HEAVY": Plain(
        "A paid site is too much for our crawl",
        "The site was read, and judging it needs more memory or time than we allow.",
        "Have the limit looked at, then let the order go on. Or stop it and refund the client.",
        PAID_WAITS,
    ),
    "INVOICE_NEEDS_ANDRE": Plain(
        "An invoice waits for your yes",
        "The invoice for an audit is drafted. It goes to nobody before you say yes.",
        "Approve it or void it in Finance.",
        WAITS,
    ),
    "INVOICE_REFUSED": Plain(
        "Finance refused an invoice",
        "Finance did not make or keep the invoice for this order.",
        "Have it settled in Finance, then let the order go on.",
        WAITS,
    ),
    "REMINDER_NOT_SENT": Plain(
        "A reminder to a client was refused",
        "Our reminder to this client did not go out: his mail address may be wrong.",
        "Check his address.",
        "the next reminder is tried on its own day, and the order closes by itself on day 14.",
    ),
    # ---- the payment
    "PAGE_REFUSED": Plain(
        "A client cannot pay",
        "Finance refused the payment page for this order.",
        "Have it settled in Finance, then let the order go on.",
        "the client cannot pay.",
    ),
    "ADDRESS_NEEDS_NEW_PAGE": Plain(
        "A payment page went to a wrong address",
        "You corrected the address. The old page is being closed and a new one goes to the right address.",
        ITSELF,
        "it goes on by itself, usually within the hour.",
    ),
    "PAGE_NOT_CLOSED": Plain(
        "The payment page of a stopped order is still open",
        "The order may not go on, but Finance has not closed its page at Stripe. We ask again every hour.",
        "Look at Finance if it lasts.",
        "the client could still pay there for up to 23 hours. Then you get a mail that a refund is due.",
    ),
    "PAYMENT_PAGE_NOT_GIVEN": Plain(
        "A client wants to pay and got no payment page",
        "He pressed the button, and Finance or Stripe gave us no page. He was told to try again.",
        "Look at Finance and Stripe.",
        "he may give up. His link goes on working, and nobody is charged.",
    ),
    "SECOND_PAYMENT_ON_ITS_WAY": Plain(
        "A client is paying twice",
        "The price is here, and a second payment of his is under way. The audit does not start before that is over.",
        "Wait. If it arrives, give it back in Stripe.",
        "the audit starts by itself if the second payment fails.",
    ),
    "RULES_NOT_IN_FORCE": Plain(
        "Our own setup is missing: Finance's rules are not in force",
        "Finance makes no invoice before you have approved its rules.",
        "Approve them in Finance. Then the order goes on by itself.",
        WAITS,
    ),
    "CARD_DISABLED": Plain(
        "Our own setup is missing: Finance does not take cards",
        "The invoice offers card and bank, and cards are switched off in Finance.",
        "Have card payments switched on in Finance. Then the order goes on by itself.",
        WAITS,
    ),
    "INVOICE_STAYS_ISSUED": Plain(
        "The invoice of a closed order stays in the books",
        "The order is closed and its payment page too, so nobody can pay. Finance still shows the invoice as open.",
        "Void it in Finance.",
        "it stays on the list of open invoices. Nobody is charged.",
    ),
    "STORE_REFUSED_AT_PAYMENT": Plain(
        "A client wanted to pay, and we cannot audit his store any more",
        "We checked the store once more when he pressed the button. He got no payment page and was not charged by us.",
        "Stop the order and void its invoice in Finance. Or wait: if he presses again, we check again.",
        CLOSES,
    ),
    "STORE_NOT_CHECKED_AT_PAYMENT": Plain(
        "A client wanted to pay, and we could not check his store",
        "Our service that reads stores did not answer in time, so he got no payment page. He was asked to try again.",
        "Nothing, if it was once. If it goes on, have that service looked at.",
        "he can try again at any time until day 14.",
    ),
    "PAYMENT_NOT_COMPLETE": Plain(
        "A payment has begun and is not complete",
        "We saw money for this order, but not all of it is here.",
        "Look at the payment in Finance or Stripe.",
        "the audit does not start.",
    ),
    "MONEY_UNCLEAR": Plain(
        "Finance cannot say what happened to a payment",
        "The records about this payment do not agree.",
        "Settle it in Finance.",
        "nothing goes out for this order.",
    ),
    "INVOICE_CHANGED": Plain(
        "An invoice was changed after we made it",
        "The invoice in Finance is not the one this order was made with.",
        "Look at the invoice in Finance and find out who changed it.",
        "nothing goes out for this order.",
    ),
    "WRONG_CLIENT": Plain(
        "A service answered for another client",
        "We asked about one client and got an answer about another one. We did not use it.",
        "Have this looked at today: it must never happen.",
        "nothing goes out for this order.",
    ),
    # ---- the audit
    "AUDIT_CANNOT": Plain(
        "A paid audit cannot be done as it is",
        "The client has paid, and the audit was refused.",
        "Have the cause looked at, then let it go on, or stop it and refund the client.",
        PAID_WAITS,
    ),
    "AUDIT_TAKES_LONG": Plain(
        "A paid audit takes more than a week",
        "The client has paid, and his audit is not done after seven days.",
        "Have it looked at.",
        PAID_WAITS,
    ),
    "NEEDS_ANDRE": Plain(
        "An audit waits for you",
        "This audit does not go on before you have done your part at the service that runs it.",
        "Look at the order there.",
        PAID_WAITS,
    ),
    "REPORT_REFUSED": Plain(
        "A report could not be made",
        "The audit is done, but no report we may show came out of it.",
        "Have it looked at, then let it go on.",
        PAID_WAITS,
    ),
    "REPORT_NEEDS_ANDRE": Plain(
        "A report is ready for you to check",
        "A client's report is done. He does not get it before you release it.",
        "Read it, then release it or reject it. If you reject it, the audit is made again.",
        PAID_WAITS,
    ),
    "RELEASE_DOES_NOT_FIT": Plain(
        "You released a report that has changed since",
        "The report is not the one you looked at, so it did not go out.",
        "Read the present one and release it again.",
        PAID_WAITS,
    ),
    "DELIVERY_REFUSED": Plain(
        "A finished report did not reach its client",
        "The report is released, but our mail with the link could not be delivered, or nobody knows if it was.",
        "Check his mail address and correct it, or let it go on: then he gets a new link.",
        "the client has paid and has no report.",
    ),
    "NOTICE_NOT_SENT": Plain(
        "A waiting client was not told that it takes longer",
        "He paid a week ago and has no report yet. Our mail about that was refused.",
        "Tell him yourself.",
        "he hears nothing until the report is ready.",
    ),
    # ---- money that goes back
    "PARTLY_TAKEN_BACK": Plain(
        "The money for an order is not right",
        "Part of the payment is missing or went back, or there is more than the price.",
        "Look at the payment in Finance or Stripe.",
        "nothing goes out for this order.",
    ),
    "FINANCE_DOES_NOT_SAY_YES": Plain(
        "Finance does not say any more that an order is paid",
        "The order was paid, and Finance now does not confirm the money.",
        "Look at the payment in Finance.",
        "nothing goes out for this order.",
    ),
    "DISPUTE_OPEN": Plain(
        "A client disputes his payment",
        "The client's bank asks for the money back.",
        "Answer the dispute in Stripe. Stripe shows the last day for it.",
        "the dispute is lost when that day is over.",
    ),
    "MONEY_HELD": Plain(
        "A client's payment is on hold in Finance",
        "Finance holds this payment, because Compliance did not allow the client when it arrived.",
        "Once Compliance allows the client, release the payment in Finance. Do not refund before that.",
        "nothing goes out for this order.",
    ),
    "CLIENT_CANCELS": Plain(
        "A client who has paid wants to cancel",
        "He asked to cancel after his payment.",
        "Decide: go on, or stop the order and refund him.",
        "the audit goes on as if he had not asked.",
    ),
    "REFUND_IS_DUE": Plain(
        "A refund is due",
        "This order was stopped after the client had paid. The money is here and free.",
        "Refund him in Stripe.",
        "he waits for his money and may dispute the payment.",
    ),
    "NO_REFUND_NOW": Plain(
        "Do not refund a stopped order yet",
        "This order was stopped, but a dispute, a hold or another payment is still open. A refund now could pay twice.",
        "Wait. You get another mail when the refund is due.",
        "nothing is lost.",
    ),
    "CHARGED_BACK": Plain(
        "The bank took a client's payment back",
        "The client has his report, and the bank has taken the money back.",
        "Decide whether you want to follow it up.",
        "the money stays gone.",
    ),
    "ALL_MONEY_BACK": Plain(
        "A client with a report has all his money back",
        "The whole payment was refunded after the report was delivered.",
        "If you did not refund him, look at it in Stripe.",
        "nothing more happens.",
    ),
    "BANK_TOOK_IT_BACK": Plain(
        "A bank payment failed after it had arrived",
        "The client's bank took the payment back. He has paid nothing now.",
        "Ask the client.",
        "the money stays gone.",
    ),
    "PART_OF_THE_MONEY": Plain(
        "Part of a payment is missing",
        "Not all of the price is here.",
        "Look at the payment in Finance or Stripe.",
        "nothing is refunded and nothing is charged by itself.",
    ),
    "EXTRA_MONEY_IS_WITH_US": Plain(
        "A client paid too much",
        "There is more money for this order than its price.",
        "Give the extra money back in Stripe.",
        "we keep money that is not ours, and he may dispute it.",
    ),
    "INVOICE_NOT_KNOWN": Plain(
        "We do not know yet whether a closed order has an invoice",
        "The order was closed while Finance was making its invoice.",
        "You have nothing to do now: we ask Finance again every hour.",
        "the order stays open until Finance answers.",
    ),
    "INVOICE_IS_TO_BE_VOIDED": Plain(
        "An invoice of a closed order is still open",
        "The order is closed, but its invoice could still be paid.",
        "Void the invoice in Finance.",
        "the client could still pay for an audit he does not get.",
    ),
    "MONEY_ON_ITS_WAY": Plain(
        "A payment is on its way for a closed order",
        "The order was closed while the client was paying.",
        "Wait. If the money arrives, you get a mail that a refund is due.",
        "it goes on by itself; a bank payment takes some days.",
    ),
    "CLOSING_REFUSED": Plain(
        "An order cannot be closed",
        "Finance does not say clearly that no money can arrive any more.",
        "Look at the invoice in Finance.",
        "the order stays open.",
    ),
    "MONEY_MOVED_AFTER_THE_END": Plain(
        "Money moved on an order that was finished",
        "Finance now says something else about this order than when it ended.",
        "Look at the payment in Finance or Stripe.",
        "it stays on your list until you have marked it as seen.",
    ),
    # ---- afterwards
    "ACCESS_IS_TO_BE_REMOVED": Plain(
        "We can still read a store we do not need any more",
        "This client's order is over, and his store is still connected.",
        "Have the connection removed.",
        "we keep access that we promised to give back.",
    ),
    "CLEANUP_REFUSED": Plain(
        "A finished order cannot be put away",
        "Finance is not clear about this order's money, so its files are kept.",
        "Look at the payment in Finance.",
        "the files go on their last day whatever Finance says.",
    ),
    "LAST_DAY_NEAR": Plain(
        "A client's files are deleted soon",
        "In about two weeks the last files of this order go, also if a dispute is still open.",
        "If you need the report as proof, save it now.",
        "they are deleted for good.",
    ),
    "FILES_NOT_DELETED": Plain(
        "Files of a client could not be deleted",
        "Their time is over, but the disk did not let them go.",
        "Have the server's disk looked at.",
        "we try again every hour, and keep what we promised to delete.",
    ),
    # ---- the desk and its neighbours
    "KILL_SWITCH": Plain(
        "An order is stopped by the emergency switch",
        "The switch is on for this order, so nothing goes out.",
        "Set the switch back when it may go on.",
        "the order waits.",
    ),
    "PROVIDER_SILENT": Plain(
        "One of our services does not answer",
        "An order waits for a service that has not answered for an hour or more.",
        "You have nothing to do if it comes back today. Otherwise have the service looked at.",
        "the order waits and goes on by itself when the service answers.",
    ),
    "CLOCK_UNSURE": Plain(
        "The audit desk's clock is wrong",
        "The server's clock and the ledger's clock do not agree, so nothing that needs a date is done.",
        "Have the server's clock looked at.",
        "no order goes on.",
    ),
    "WIPED_FILES_CAME_BACK": Plain(
        "Deleted files came back and were deleted again",
        "Files of a finished order were on the disk again, probably from a backup.",
        "Ask whoever restored a backup.",
        "nothing: they are gone again.",
    ),
    "ORDERS_REFUSED": Plain(
        "New audit orders were refused",
        "One or more orders could not be taken: a second order of the same client, or a statement is missing.",
        "Have the refused orders looked at.",
        "those clients wait for an answer.",
    ),
    # ---- a store that cannot be read now
    "STORE_READS_DISABLED": Plain(
        "Reading stores is switched off",
        "The switch that stops all reading of stores is on.",
        "Set it back when reading may go on.",
        "no store audit goes on.",
    ),
    "COMPLIANCE_NOT_ACTIVATED": Plain(
        "Compliance has not activated a client for reading his store",
        "Without that yes we do not read his store.",
        "Look at the client in Compliance.",
        "the order waits.",
    ),
    "STORE_CONFIG_INVALID": Plain(
        "Our list of store connections has a mistake",
        "The list on our side cannot be read. This is our fault, not the client's.",
        "Have the list corrected.",
        "no store audit goes on.",
    ),
    "STORE_CREDENTIAL_UNREADABLE": Plain(
        "The key to a client's store cannot be read",
        "The key is stored on our side in a way that is not safe or not readable.",
        "Have the stored key corrected.",
        "his audit waits.",
    ),
    "STORE_BUDGET_EXHAUSTED": Plain(
        "A store was read as often as it may be today",
        "We read each store only a few times a day.",
        "You have nothing to do: it goes on tomorrow.",
        "it goes on by itself tomorrow.",
    ),
    "STORE_AUTH_REFUSED": Plain(
        "A client's store refuses our key",
        "Shopify does not accept the key any more. The client may have removed our access.",
        "Ask the client for a new key.",
        "his audit waits.",
    ),
    "STORE_SHOP_UNAVAILABLE": Plain(
        "A client's shop is closed or frozen",
        "Shopify says that the shop is not available.",
        "Ask the client.",
        "his audit waits until the shop is open again.",
    ),
    "STORE_SCOPE_MISSING": Plain(
        "A client's key lacks a right to read",
        "The key we have for this store does not let us read all we need.",
        "Ask the client for a key with all the read rights on our list.",
        "his audit waits.",
    ),
    "STORE_TOKEN_HAS_WRITE_SCOPE": Plain(
        "A client's key could change his store",
        "We take only keys that can read. This one can also write, so we do not use it.",
        "Ask the client for a key that can only read.",
        "his audit waits.",
    ),
    "STORE_TOKEN_EXCESS_SCOPE": Plain(
        "A client's key can read more than we need",
        "We take only keys with the rights on our list, so we do not use this one.",
        "Ask the client for a key with only those rights.",
        "his audit waits.",
    ),
    "STORE_SHOP_MISMATCH": Plain(
        "A key opens another shop than the client's",
        "The key registered for this client belongs to another shop. We read nothing.",
        "Have the connection corrected.",
        "the order waits. Nothing is lost and nobody is charged.",
    ),
}
# for a word of a neighbour that nobody has seen before; a test keeps this service's own words out of it
UNKNOWN = Plain(
    "An audit order needs a look",
    "A service said something about this order that we have no words for yet.",
    "Have it looked at, with the code word below.",
    "the order waits.",
)
# Causes that need nothing from him, or a step he can do in Stripe's own app. For every other one there is no button on
# any screen yet, and the mail says so.
NO_STEP = frozenset(
    {
        "STORE_CANNOT_BE_READ",
        "SITE_CANNOT_BE_READ",
        "SITE_REFUSES_US",
        "SITE_ROBOTS_KEEPS_US_OUT",
        "SITE_DOES_NOT_ANSWER",
        "COUNT_NOT_EXACT",
        "ADDRESS_NEEDS_NEW_PAGE",
        "INVOICE_NOT_KNOWN",
        "MONEY_ON_ITS_WAY",
        "NO_REFUND_NOW",
        "STORE_BUDGET_EXHAUSTED",
        "PROVIDER_SILENT",
    }
)
IN_STRIPE = frozenset({"DISPUTE_OPEN", "REFUND_IS_DUE", "EXTRA_MONEY_IS_WITH_US", "ALL_MONEY_BACK"})
NO_BUTTON = (
    "There is no button for this on any screen yet, except for what you do in Stripe. Tell your build team the order "
    "number and what you decide."
)


def plain(cause: str, detail: str | None = None) -> Plain:
    w = WORDS.get(f"{cause}/{detail}") or WORDS.get(detail or "") or WORDS.get(cause) or UNKNOWN
    if detail and detail != cause and cause.startswith("OUR_RULE_"):  # which one it is
        w = w._replace(happened=w.happened.replace("one of our rules", detail))
    return w


# What Andre reads when the desk refuses what he wants to do. Nothing was changed then.
REFUSED = {
    "FILES_ARE_DELETED": (
        "The files of this order were deleted after 90 days as promised; nothing can be sent any more."
    ),
    "ORDER_IS_OVER": "The 14 days of this order are over; it closes by itself, and nothing is sent any more.",
    "ACT_FORM": "Something was missing or wrong in what was sent. Open the order again and repeat it.",
    "ADDRESS_FORM": "This is not a mail address. Check it for a typing error.",
    "ALREADY_STOPPED": "You stopped this order before, so nothing else can be done with it.",
    "ANOTHER_FINDING": "Something new happened to this order's money since you looked. Open the order again.",
    "ANOTHER_HOLD": "The order does not wait for this any more, or it waits for something new. Open the order again.",
    "ANOTHER_REPORT": "The report has changed since you looked at it. Read the present one first.",
    "CLIENT_HAS_AN_OPEN_JOB": "This client has an open order. A second one can begin when the first is finished.",
    "CLIENT_STATEMENT_MISSING": "The client left a question unanswered in his order. Ask him.",
    "NOT_IN_THIS_STATE": "This is not possible at the point where the order is now.",
    "NOT_THE_FIXED_PRICE": "The price of the order is not our price.",
    "NO_SUCH_JOB": "There is no order with this number.",
    "OLD_ACT": "You have done something else with this order since. Open the order again.",
    "OLD_MOVE_NUMBER": "The order has moved on since you looked. Open the order again.",
    "ORDER_FORM": "The order is not complete or not readable. A site audit needs the address of the site, as https://example.com.",
    "ORDER_ID_USED": "This order number was used before, for another order.",
    "PRODUCT_NOT_SOLD": "We do not sell this kind of audit at the moment.",
    "REQUEST_ID_USED": "This was sent before with something else in it. Nothing was done; start again.",
    "NO_REPORT": "There is no report for this order, or it was deleted on its day.",
    "REASON_NEEDED": "Say why, in a word: this closes the order for good.",
    "REJECTED_TWICE": "You rejected this report twice. Stop the order and refund the client, or release it.",
    "SAME_ADDRESS": "This is the address we have already.",
    "TOO_MANY_OPEN_JOBS": "Too many orders are open at the same time. Finish some first.",
}


def refusal(code: str) -> str:
    return REFUSED.get(code, "This was not possible, and nothing was changed.")


# Where an order stands
STATES = {
    "TAKEN": "just arrived",
    "CONTRACT": "waits for the client to accept the documents",
    "CLEARANCE": "waits for Compliance",
    "ACCESS": "waits for a store or site we can read",
    "INVOICE": "its invoice is being made",
    "PAYMENT": "waits for the client's payment",
    "AUDIT": "paid; the audit is running",
    "DOCUMENT": "paid; the report is being made",
    "RELEASE": "paid; the report waits for you",
    "DELIVERY": "released; on its way to the client",
    "DELIVERED": "the client has his report",
    "CLOSING": "is being closed; no money may arrive any more",
    "REFUND_DUE": "stopped after payment; the client gets his money back",
    "DONE": "finished",
    "CLOSED_UNPAID": "closed; nobody was charged",
    "REFUNDED": "closed; the client has his money back",
    "CHARGED_BACK": "closed; the bank took the money back",
    "CLOSED_BY_ANDRE": "closed by you",
}
SITE_ACCESS = "waits for the client to show that the site is his, and for a look at it"
# What he reads when an act is taken
DONE = {
    "stop": "The order is stopped. It closes as soon as no payment can arrive any more.",
    "stop_paid": "The order is stopped, and nothing more goes to the client. You get a mail when his refund is due.",
    "continue": "The order goes on.",
    "release": "The report is released. The client gets it within minutes, if his payment still stands.",
    "reject": "The report is rejected. The audit is made again.",
    "seen": "It is marked as seen.",
    "address": (
        "The address is corrected. From now on every mail goes there; a report that was sent already goes out again."
    ),
}
DONE_BEFORE = "This was done before, and it was not done twice."
NOT_SURE = "The desk cannot confirm this now. Do the same again in a few minutes: it is never done twice."

TOO_MANY_WRONG = (
    "Too many wrong tokens came from this place. Nothing was done. Wait {time}, then try again with the right ones."
)

# What ``/health`` says
HEALTH = {
    None: "The audit desk works.",
    "NOT_CHECKED_YET": "The desk has not reached the ledger since it started. It does nothing yet and tries again.",
    "CLOCK_UNSURE": "The server's clock and the ledger's clock do not agree. Nothing that needs a date is done.",
    "NOTHING_LANDS": "Nothing can be written down: the ledger does not answer, or the disk takes nothing more.",
    "WORKER_STANDS": "The part that does the work stands still. A restart helps.",
    "A_LOOK_IS_OVERDUE": "An order was not looked at in time.",
    "A_JOB_HAS_AN_ERROR": "One order runs into a mistake in the program. The others go on.",
    "LOG_WRITE_FAULT": "The disk did not take a line of the desk's log. Nothing goes on before it is looked at.",
    "ANDRE_IS_NOT_TOLD": "Mails to Andre have not gone out for a day.",
    "THE_LEDGER_KNOWS_MORE_THAN_THIS_DISK": "The ledger knows more than this disk: it is an older copy, or a new disk.",
    "THE_LEDGER_DOES_NOT_KNOW_THIS_LOG": "The ledger does not know this log: another ledger, or another disk.",
    "LEDGER_HOLDS_ANOTHER_RECORD": "The ledger holds another record in this place: two desks may have been running.",
    "PENDING_LINE_DOES_NOT_FIT": "A line that was begun does not fit this log: the folder was mixed with another one.",
    "LOG_FORMAT_UNKNOWN": "The log was written by another version of this program.",
    "MOVE_NOT_ALLOWED": "The log holds a step that cannot have happened. Somebody changed it.",
    "UNKNOWN_RECORD": "The log holds a line that this version does not know.",
}


def health(why: str | None) -> str:
    return HEALTH.get(why, "Something is wrong with the audit desk.")
