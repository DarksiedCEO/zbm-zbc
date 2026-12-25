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
WAITS = "the order waits."
HE_WAITS = "he waits for his report. After a week he hears once that it takes longer."
NO_INVOICE = "no store audit gets an invoice or a payment page."
CLOSES = "the order closes by itself on day 14."
STAYS = "the order waits until this is settled: its days stand still meanwhile."  # instead of CLOSES, when that is so
MONEY = "Do what the line about the money says."  # ``money_line``: nothing here speaks of it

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
        "every order waits. A payment that Finance holds already does not go on by itself: see to it there.",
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
        "no client can order a store audit, and every order that needs the checks waits.",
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
        "Before each invoice and each payment we test whether a scan would run through. The scanner does not "
        "offer that test.",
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
        "After the payment page a client would have landed on another page than ours, or on an error.",
        "Have both return addresses at Finance set to the portal's page.",
        NO_INVOICE,
    ),
    "STRIPE_EVENTS_REFUSED": Plain(
        "Our own setup is wrong: Finance does not accept what Stripe reports",
        "Stripe reports each payment to us, signed with a secret. Finance holds another secret and refuses "
        "the reports.",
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
        "The scanner's token for the ledger is not the right one. A scan would have failed.",
        "Have the ledger's token set at the scanner.",
        NO_INVOICE,
    ),
    "LEDGER_ROUTE_REFUSED": Plain(
        "Our own setup is wrong: the scanner has no right to use the ledger",
        "The ledger knows the scanner and does not let it in. A scan would have failed.",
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
        "The scanner signs with a key that the checks do not accept. A scan would have failed.",
        "Have the same key set at the scanner and at detection.",
        NO_INVOICE,
    ),
    "DETECTION_ROUTE_REFUSED": Plain(
        "Our own setup is wrong: a check of the audit is closed to the scanner",
        "The scanner is known, and one of the checks does not let it in. A scan would have failed.",
        "Have it looked at: detection is probably an older version than the scanner.",
        NO_INVOICE,
    ),
    "DETECTION_UNREADABLE": Plain(
        "Our own setup is wrong: the scanner and the checks do not understand each other",
        "One of the checks gave an answer that the scanner cannot use. A scan would have failed.",
        "Have it looked at: the two are probably of different versions.",
        NO_INVOICE,
    ),
    "PAYMENT_METHODS_REFUSED": Plain(
        "A client's key does not let us read the payment methods of his orders",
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
        "A client's store is too large for our audit: the order was closed",
        "We counted the orders before the invoice. The store has more than we can read.",
        "You have nothing to do. We tell the client by mail; if that mail is refused, you hear of it.",
        "the order stays closed.",
    ),
    "STORE_CANNOT_BE_READ/MORE_POINTS_THAN_LIMIT": Plain(
        "A client's store is too large for our audit: the order was closed",
        "We counted the orders before the invoice. Shopify would not let us read so many.",
        "You have nothing to do. We tell the client by mail; if that mail is refused, you hear of it.",
        "the order stays closed.",
    ),
    "STORE_CANNOT_BE_READ/MORE_TIME_THAN_LIMIT": Plain(
        "A client's store is too large for our audit: the order was closed",
        "We counted the orders before the invoice. Reading them would take longer than a report stays true.",
        "You have nothing to do. We tell the client by mail; if that mail is refused, you hear of it.",
        "the order stays closed.",
    ),
    "STORE_CANNOT_BE_READ/STORE_QUERY_TOO_COSTLY": Plain(
        "A client's store is too large for our audit: the order was closed",
        "Shopify does not let us read even one order of this store at a time.",
        "You have nothing to do. We tell the client by mail; if that mail is refused, you hear of it.",
        "the order stays closed.",
    ),
    "STORE_CANNOT_BE_READ/STORE_CURRENCY_UNSUPPORTED": Plain(
        "A client's store does not sell in US dollars: the order was closed",
        "Our audit works in US dollars only. We found it out before the invoice.",
        "You have nothing to do. We tell the client by mail; if that mail is refused, you hear of it.",
        "the order stays closed.",
    ),
    "STORE_CANNOT_BE_READ/NOTHING_TO_AUDIT": Plain(
        "A client's store has nothing that we could judge: the order was closed",
        "We looked before the invoice. It lacks the orders, products or menus that the report is about.",
        "You have nothing to do. We tell the client by mail; if that mail is refused, you hear of it.",
        "the order stays closed.",
    ),
    "STORE_CANNOT_BE_READ": Plain(
        "A client's store cannot be audited: the order was closed",
        "We checked the store before the invoice. It is too large for us, or it does not sell in US dollars.",
        "You have nothing to do. We tell the client by mail; if that mail is refused, you hear of it.",
        "the order stays closed.",
    ),
    "REFUSAL_NOT_SENT": Plain(
        "A client was not told that we cannot audit his store",
        "His order was closed, but our mail to him was refused.",
        "Tell him yourself, by phone or another address.",
        "he does not know why nothing happens.",
    ),
    "COUNT_NOT_EXACT": Plain(
        "We cannot say yet how large a client's store is",
        "Shopify gave no exact number of orders, so no invoice or payment page is made.",
        "You have nothing to do now: we ask again every hour.",
        WAITS,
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
        "A mail to a client about his part was refused",
        "We asked him for something that only he can do, and our mail did not go out: his address may be wrong.",
        "Check his address.",
        "the next one is tried on its own day.",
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
        "A payment page that should be closed is still open",
        "No payment is wanted there now, but Finance has not closed the page at Stripe. We ask again every hour.",
        "Look at Finance if it lasts.",
        "the client could still pay there for up to 23 hours.",
    ),
    "PAYMENT_PAGE_NOT_GIVEN": Plain(
        "A client wants to pay and got no payment page",
        "For an hour his presses gave him no page: Finance, Stripe or another of our services did not answer.",
        "Look at Finance and Stripe, and at the services that your list names as silent.",
        "he may give up. His link goes on working.",
    ),
    "SECOND_PAYMENT_ON_ITS_WAY": Plain(
        "A second payment of a client is under way",
        "There is one payment for his order already, and he has begun another one.",
        "Wait until it has arrived or failed. Then do what the line about the money says.",
        "it stays on your list until the second payment is settled.",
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
        "The order is closed and its payment page too. Finance still shows the invoice as open.",
        "Void it in Finance.",
        "it stays on the list of open invoices.",
    ),
    "STORE_REFUSED_AT_PAYMENT": Plain(
        "A client wanted to pay, and we cannot audit his store any more",
        "We checked the store once more when he pressed the button, and he got no payment page.",
        "Stop the order and void its invoice in Finance. Or wait: if he presses again, we check again.",
        CLOSES,
    ),
    "STORE_NOT_CHECKED_AT_PAYMENT": Plain(
        "A client wanted to pay, and we could not check his store",
        "Our service that reads stores did not answer in time, so he got no payment page. He was asked to try again.",
        "Nothing, if it was once. If it goes on, have that service looked at.",
        "he can press again, as long as his link works.",
    ),
    "PAYMENT_NOT_COMPLETE": Plain(
        "A payment has begun and is not complete",
        "Something was seen for this order, but Finance does not say that it is the whole price.",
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
        "An audit cannot be done as it is",
        "The payment step is behind him, and the audit was refused.",
        "Have the cause looked at, then let it go on, or stop the order.",
        HE_WAITS,
    ),
    "AUDIT_TAKES_LONG": Plain(
        "An audit takes more than a week",
        "This client's audit is not done after seven days.",
        "Have it looked at.",
        HE_WAITS,
    ),
    "NEEDS_ANDRE": Plain(
        "A site audit waits for you",
        "This audit does not start, or its report is not made, before you say so.",
        "Start it in the SEO department.",
        HE_WAITS,
    ),
    "REPORT_REFUSED": Plain(
        "A report could not be made",
        "The audit is done, but no report we may show came out of it.",
        "Have it looked at, then let it go on.",
        HE_WAITS,
    ),
    "REPORT_NEEDS_ANDRE": Plain(
        "A report is ready for you to check",
        "A client's report is done. He does not get it before you release it.",
        "Read it, then release it or reject it. If you reject it, the audit is made again.",
        HE_WAITS,
    ),
    "RELEASE_DOES_NOT_FIT": Plain(
        "You released a report that has changed since",
        "The report is not the one you looked at, so it did not go out.",
        "Read the present one and release it again.",
        HE_WAITS,
    ),
    "DELIVERY_REFUSED": Plain(
        "A finished report did not reach its client",
        "The report is released, but our mail with the link could not be delivered, or nobody knows if it was.",
        "Check his mail address and correct it, or let it go on: then he gets a new link.",
        "the client has no report.",
    ),
    "NOTICE_NOT_SENT": Plain(
        "A waiting client was not told that it takes longer",
        "His audit began a week ago and he has no report yet. Our mail about that was refused.",
        "Tell him yourself.",
        "he hears nothing until the report is ready.",
    ),
    # ---- money that goes back
    "PARTLY_TAKEN_BACK": Plain(
        "The payment for an order is not right",
        "Finance does not say that exactly the price is here.",
        MONEY,
        "nothing goes out for this order.",
    ),
    "FINANCE_DOES_NOT_SAY_YES": Plain(
        "Finance does not confirm a payment any more",
        "It did before, and now it does not.",
        "Look at the payment in Finance.",
        "nothing goes out for this order.",
    ),
    "DISPUTE_OPEN": Plain(
        "A client disputes his payment",
        "His bank asks for it.",
        MONEY,
        "the dispute is lost when its last day is over.",
    ),
    "MONEY_HELD": Plain(
        "A client's payment is on hold in Finance",
        "Compliance did not allow the client when it arrived.",
        MONEY,
        "nothing goes out for this order.",
    ),
    "CLIENT_CANCELS": Plain(
        "A client wants to cancel, and his audit has begun",
        "He asked to cancel after the payment step.",
        "Decide: let it go on, or stop the order.",
        "the audit goes on as if he had not asked.",
    ),
    "REFUND_IS_DUE": Plain(
        "A stopped order: its payment waits for you",
        "This order is over, and no report goes to the client.",
        MONEY,
        "he waits, and may ask his bank.",
    ),
    "NO_REFUND_NOW": Plain(
        "A stopped order: leave its payment alone for now",
        "This order is over, and something about its payment is not settled.",
        MONEY,
        "you hear of it again when it is settled.",
    ),
    "CHARGED_BACK": Plain(
        "The bank took a client's payment back",
        "Finance reports it for this order.",
        "Decide whether you want to follow it up.",
        "nothing more happens by itself.",
    ),
    "ALL_MONEY_BACK": Plain(
        "A client's payment went back to him",
        "Finance reports it for this order.",
        "If this was not you, look at it in Stripe.",
        "nothing more happens by itself.",
    ),
    "BANK_TOOK_IT_BACK": Plain(
        "A bank payment failed after it had arrived",
        "The client's bank took it back.",
        "Ask the client.",
        "nothing more happens by itself.",
    ),
    "PART_OF_THE_MONEY": Plain(
        "Not the whole price of an order is here",
        "Finance reports less than the price.",
        MONEY,
        "nothing happens by itself.",
    ),
    "EXTRA_MONEY_IS_WITH_US": Plain(
        "More than the price of an order is here",
        "Finance reports more than the price.",
        MONEY,
        "we keep what is not ours, and he may dispute it.",
    ),
    "INVOICE_NOT_KNOWN": Plain(
        "We do not know yet whether a closed order has an invoice",
        "The order was closed while Finance was making its invoice.",
        "You have nothing to do now: we ask Finance again every hour.",
        "the order stays open until Finance answers.",
    ),
    "INVOICE_IS_TO_BE_VOIDED": Plain(
        "An invoice of a closed order is still open",
        "The order is closed, but its invoice is not.",
        "Void the invoice in Finance.",
        "the client could still pay for an audit that he does not get.",
    ),
    "MONEY_ON_ITS_WAY": Plain(
        "A payment is under way for a closed order",
        "The order was closed while the client was paying.",
        "Wait. If it arrives, the order comes to your list as one whose payment waits for you.",
        "it goes on by itself; a bank payment takes some days.",
    ),
    "CLOSING_REFUSED": Plain(
        "An order cannot be closed",
        "Finance does not say clearly that no money can arrive any more.",
        "Look at the invoice in Finance.",
        "the order stays open.",
    ),
    "MONEY_MOVED_AFTER_THE_END": Plain(
        "Something moved in the payment of a finished order",
        "Finance now says something else about this order than when it ended.",
        "Do what the line about the money says, then mark it as seen.",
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
    "SECOND_PAYMENT_ON_ITS_WAY/PAYMENT": Plain(
        "A second payment of a client is under way",
        "There is one payment for his order already, and he has begun another one.",
        "Wait until it has arrived or failed. Then do what the line about the money says.",
        "the audit does not start before that is settled.",
    ),
    "CLIENT_CANCELS/DELIVERED": Plain(
        "A client wants to cancel, and he has his report",
        "He asked to cancel after the report was delivered. There is nothing left to stop.",
        "Answer him.",
        "nothing changes.",
    ),
    "REPORT_NEEDS_ANDRE/REJECTED_TWICE": Plain(
        "A report is ready for you to check, for the last time",
        "A client's report is done. You rejected two before, so this one cannot be rejected.",
        "Read it, then release it, or stop the order.",
        HE_WAITS,
    ),
    "REPORT_NEEDS_ANDRE/COMPLETE": Plain(
        "A report is ready for you to check",
        "A client's report is done, and it could judge everything. He does not get it before you release it.",
        "Read it, then release it or reject it. If you reject it, the audit is made again.",
        HE_WAITS,
    ),
    "REPORT_NEEDS_ANDRE/PARTLY_AND_REJECTED_TWICE": Plain(
        "A report is ready for you to check, for the last time. It could judge only a part",
        "Some of its questions have no answer. You rejected two before, so this one cannot be rejected.",
        "Read what is missing, then release it, or stop the order.",
        HE_WAITS,
    ),
    "REPORT_NEEDS_ANDRE/PARTLY": Plain(
        "A report is ready for you to check. It could judge only a part",
        "Some of its questions have no answer. He does not get it before you release it.",
        "Read what is missing, then decide: release it, reject it for a new audit, or stop the order.",
        HE_WAITS,
    ),
    "REPORT_NEEDS_ANDRE/NOTHING_JUDGED": Plain(
        "A report is done, and it could judge nothing",
        "None of its questions has an answer, so a simple release is not offered.",
        "Read it, then decide: stop the order, or send the report all the same by an act of its own.",
        HE_WAITS,
    ),
    "STOP_NOT_SENT": Plain(
        "A client was not told that his audit is stopped",
        "Our mail about it was refused.",
        "Tell him yourself.",
        "he does not know why no report comes.",
    ),
    "PAPER_NAMES_NO_ORDER": Plain(
        "A client accepted a document for an order that nobody has",
        "The order number in it is not one of ours, so his order still waits for the documents.",
        "Look at the number in the link you sent him, and send him a new one with the right number.",
        "the order goes on waiting, and he is reminded of documents that he has accepted.",
    ),
    "CLOCK_UNSURE/OVER": Plain(
        "The audit desk's clock was wrong for a while",
        "The server's clock and the ledger's clock did not agree, so nothing that needs a date was done. "
        "They agree again.",
        "If it comes back, have the server's clock looked at.",
        "every order goes on by itself.",
    ),
    # ---- the desk after its disk came back from a backup
    "RESTORED/SAME_NIGHT": Plain(
        "The audit desk was restored from a backup, and orders may be missing",
        "The ledger came back from the same night, so nobody knows which orders came after it.",
        "Compare Stripe and your mails since that night with your list. The runbook says what to do "
        "with a missing order.",
        "a client whose order is missing hears nothing from us.",
    ),
    "RESTORED": Plain(
        "The audit desk was restored from a backup",
        "Its disk came back as it was in the night of the backup. What was done since then was read again if possible.",
        "Look at your list of orders. An order stops by itself where something might be sent or run a second time.",
        "every other order goes on by itself.",
    ),
    "ORDER_LOST": Plain(
        "An order went with the audit desk's disk",
        "It was taken after the last backup, and its content is gone. It had come to this point: not known.",
        "Enter the same order again: it goes on where it was. Or settle it in Finance and take it off your list.",
        "nothing goes on for this client.",
    ),
    "MAIL_BEFORE_THE_RESTORE": Plain(
        "A client's link went with the audit desk's disk",
        "Before the restore he got a mail with a private link, or may have got it. That link does not work any more.",
        "Let the order go on: then he gets a new link.",
        "he cannot use that link.",
    ),
    "RUN_BEFORE_THE_RESTORE": Plain(
        "A finished audit went with the audit desk's disk",
        "The audit was run before the restore, and its result is gone.",
        "Let the order go on: then the store is read once more.",
        HE_WAITS,
    ),
    "MAIL_IN_DOUBT": Plain(
        "Nobody knows whether a client got a mail before the restore",
        "The desk and the ledger came back from the same backup, so nothing says what was sent since.",
        "Let the order go on: then he gets the mail now, perhaps a second time.",
        WAITS,
    ),
    "RUN_IN_DOUBT": Plain(
        "Nobody knows whether an audit was run before the restore",
        "The desk and the ledger came back from the same backup, so nothing says what was run since.",
        "Let the order go on: then the store is read, perhaps a second time.",
        HE_WAITS,
    ),
    "STOP_BEFORE_THE_RESTORE": Plain(
        "You had stopped an order, and the restore does not know why",
        "The ledger says that you stopped this order after the backup. Your reason went with the disk.",
        "Stop it again. If it shall go on after all, let it go on.",
        "nothing more happens in this order.",
    ),
    "CANCEL_BEFORE_THE_RESTORE": Plain(
        "A client had cancelled an order before the restore",
        "The ledger says that his wish to cancel was written down after the backup.",
        "Stop the order. If it shall go on after all, let it go on.",
        "nothing more happens in this order.",
    ),
    "ADDRESS_BEFORE_THE_RESTORE": Plain(
        "You had corrected a client's address before the restore",
        "The right address went with the disk. The desk has only the old one.",
        "Correct the address again. If the old one is right after all, let the order go on.",
        "nothing goes to this client.",
    ),
    # ---- the desk and its neighbours
    "PROVIDER_IS_BACK": Plain(
        "A service that was silent answers again",
        "An order had waited for it for an hour or more.",
        ITSELF,
        "the order goes on by itself.",
    ),
    "LEDGER_SILENT": Plain(
        "The audit desk stands still: the ledger does not answer",
        "For an hour nothing could be written down, and nothing is done without that. No order goes on.",
        "Have the ledger looked at today.",
        "every order waits, and goes on by itself when the ledger answers.",
    ),
    "LOG_NOT_WRITABLE": Plain(
        "The audit desk stands still: its disk takes nothing more",
        "For an hour nothing could be written down, and nothing is done without that. No order goes on.",
        "Have the server's disk looked at today.",
        "every order waits, and goes on by itself when the disk works.",
    ),
    "LEDGER_IS_BACK": Plain(
        "The ledger answers again, and the audit desk works",
        "Nothing could be written down for more than an hour. That is over.",
        ITSELF,
        "every order goes on by itself.",
    ),
    "DISK_IS_BACK": Plain(
        "The audit desk's disk works again",
        "Nothing could be written down for more than an hour. That is over.",
        "Have the disk looked at all the same.",
        "every order goes on by itself.",
    ),
    "STOP_FILE_NOT_UNDERSTOOD": Plain(
        "Every order is stopped: the emergency switch names something that is no order",
        "The file of the switch holds a word that is no order number of ours, or cannot be read. So everything stands still.",
        "Correct the number in it. Take the file away when nothing shall be stopped.",
        "no order goes on, for any client.",
    ),
    "LOOK_FAILS": Plain(
        "An order runs into a mistake in our program",
        "The desk tried three times or more to go on with it and failed in the same way.",
        "Tell your build team the order number and the code word below.",
        "the order waits. It goes on by itself when the program is mended.",
    ),
    "ORDER_FILE_GONE": Plain(
        "The content of an order is gone",
        "The order is in the desk's log, and its file is not on the disk. So it cannot go on.",
        "Stop it, and enter it again with a new order id.",
        "the order waits, and the client hears nothing.",
    ),
    "STRIPE_TEST_KEYS": Plain(
        "Our own setup is wrong: Finance works with Stripe's test keys",
        "No real card or bank can be used with them, so no client gets a payment page.",
        "Have Stripe's live keys set at Finance. For a sandbox, set the audit desk's own switch for test keys.",
        NO_INVOICE,
    ),
    "PORTAL_BACK_PAGE_BROKEN": Plain(
        "Our own setup is wrong: the page after Stripe is broken",
        "After Stripe a client would have landed on an error instead of our page.",
        "Have the portal looked at.",
        NO_INVOICE,
    ),
    "AUDIT_QUEUE_IS_LONG": Plain(
        "An audit will take more than a day: large stores are before it",
        "Stores are read one after the other, and by what we know now this one is not done within a day.",
        "You have nothing to do. If it matters, tell the client that it takes a little longer.",
        "it goes on by itself, in the order in which the audits began.",
    ),
    "EARLIER_READS_FIRST": Plain(
        "An audit waits for its turn",
        "Two stores are read at a time, and those that began earlier come first.",
        ITSELF,
        "it goes on by itself.",
    ),
    "STORE_SYNC_IN_PROGRESS": Plain(
        "A store is being read by something else for more than an hour",
        "Only one read of a store can run at a time, and another one does not end.",
        "Have the service that reads stores looked at.",
        "the order waits, and goes on by itself when the other read ends.",
    ),
    "STORE_SYNC_CAPACITY": Plain(
        "The service that reads stores has had no place left for more than an hour",
        "Other reads take all places, so this store waits for its turn.",
        "If it goes on, have that service looked at.",
        "the order waits, and goes on by itself when it gets a place.",
    ),
    "SCAN_IN_PROGRESS": Plain(
        "The scanner has been busy for more than an hour",
        "Another scan runs, so this one waits for its turn.",
        "If it goes on, have the scanner looked at.",
        "the order waits, and goes on by itself when the other scan ends.",
    ),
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
        "the order waits.",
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
        "COUNT_NOT_EXACT",
        "ADDRESS_NEEDS_NEW_PAGE",
        "INVOICE_NOT_KNOWN",
        "MONEY_ON_ITS_WAY",
        "NO_REFUND_NOW",
        "STORE_BUDGET_EXHAUSTED",
        "PROVIDER_SILENT",
        "PROVIDER_IS_BACK",
        "LEDGER_IS_BACK",
        "AUDIT_QUEUE_IS_LONG",
        "EARLIER_READS_FIRST",
    }
)
IN_STRIPE = frozenset({"DISPUTE_OPEN", "REFUND_IS_DUE", "EXTRA_MONEY_IS_WITH_US", "ALL_MONEY_BACK"})
NO_BUTTON = (
    "There is no button for this on any screen yet, except for what you do in Stripe. Tell your build team the order "
    "number and what you decide."
)


def plain(cause: str, detail: str | None = None, days_run: bool = True) -> Plain:
    """``days_run``: the order closes by itself on day 14, if nobody does anything."""
    if detail and detail.startswith("NOTHING_TO_AUDIT"):  # with or without what is missing
        detail = "NOTHING_TO_AUDIT"
    w = WORDS.get(f"{cause}/{detail}") or WORDS.get(detail or "") or WORDS.get(cause) or UNKNOWN
    if detail and detail != cause and cause.startswith("OUR_RULE_"):  # which one it is
        w = w._replace(happened=w.happened.replace("one of our rules", detail))
    if detail and cause == "ORDER_LOST":
        w = w._replace(happened=w.happened.replace("not known", detail))
    if w.otherwise == CLOSES and not days_run:
        w = w._replace(otherwise=STAYS)
    return w


# What Andre reads when the desk refuses what he wants to do. Nothing was changed then.
REFUSED = {
    "FILES_ARE_DELETED": (
        "The files of this order were deleted after 90 days as promised; nothing can be sent any more."
    ),
    "ORDER_IS_OVER": "The 14 days of this order are over; it closes by itself, and nothing is sent any more.",
    "ACT_FORM": "Something was missing or wrong in what was sent. Open the order again and repeat it.",
    "ADDRESS_FORM": (
        "This is not a mail address we can use. Type it by hand: a copied one can hold a character that nobody sees."
    ),
    "ALREADY_STOPPED": "You stopped this order before: it is stopped already. Nothing was changed.",
    "ALREADY_CLOSING": "This order is being closed already, so there is nothing to stop. Nothing was changed.",
    "SUM_NEEDED": (
        "Something of the client may be here for this order. To close it all the same, type its price as it "
        "stands in the "
        "invoice. Closing gives him nothing back."
    ),
    "REPORT_JUDGED_NOTHING": (
        "This report could judge nothing. To send it all the same is an act of its own: look at the order again."
    ),
    "LINK_STILL_WORKS": "The link that he has still works, so no new one was made.",
    "CLIENT_ID_FORM": (
        "This client id cannot be used by all our services. Give the client one of letters, digits, dots and dashes."
    ),
    "ORDER_NUMBER_USED": "Another order has the number that this order id would get. Use another order id.",
    "ANOTHER_FINDING": "Something new happened to this order's money since you looked. Open the order again.",
    "ANOTHER_HOLD": "The order does not wait for this any more, or it waits for something new. Open the order again.",
    "ANOTHER_REPORT": "The report has changed since you looked at it. Read the present one first.",
    "CLIENT_HAS_AN_OPEN_JOB": "This client has an open order. A second one can begin when the first is finished.",
    "CLIENT_HAS_A_LOST_ORDER": (
        "An order of this client went with the disk. Enter that one again, or take it off your list first."
    ),
    "LOST_ORDER_HAS_AN_INVOICE": (
        "Finance has an invoice for this order that is not void, or money for it. Settle that in Finance first."
    ),
    "CLIENT_STATEMENT_MISSING": "The client left a question unanswered in his order. Ask him.",
    "NOT_IN_THIS_STATE": "This is not possible at the point where the order is now.",
    "NOT_THE_FIXED_PRICE": "The price of the order is not our price.",
    "NO_SUCH_JOB": "There is no order with this number.",
    "OLD_ACT": "You have done something else with this order since. Open the order again.",
    "OLD_MOVE_NUMBER": "The order has moved on since you looked. Open the order again.",
    "ORDER_FORM": "The order is not complete or not readable.",
    "ORDER_ID_USED": "This order number was used before, for another order.",
    "PRODUCT_NOT_SOLD": "We do not sell this kind of audit at the moment.",
    "REQUEST_ID_USED": "This was sent before with something else in it. Nothing was done; start again.",
    "NO_REPORT": "There is no report for this order, or it was deleted on its day.",
    "REASON_NEEDED": "Say why, in a word: this closes the order for good.",
    "REJECTED_TWICE": "You rejected two reports of this order. Release this one, or stop the order.",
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
    "AUDIT": "the audit is running",
    "DOCUMENT": "the report is being made",
    "RELEASE": "the report waits for you",
    "DELIVERY": "released; on its way to the client",
    "DELIVERED": "the client has his report",
    "CLOSING": "is being closed; no payment may arrive any more",
    "REFUND_DUE": "stopped; its payment is to be settled",
    "DONE": "finished",
    "CLOSED_UNPAID": "closed before the audit began",
    "REFUNDED": "closed; its payment went back",
    "CHARGED_BACK": "closed; the bank took its payment back",
    "CLOSED_BY_ANDRE": "closed by you",
}
# What he reads when an act is taken
DONE = {
    "stop": "The order is stopped. It closes as soon as no payment can arrive any more.",
    "stop_paid": "The order is stopped, and no report goes to the client.",
    "continue": "The order goes on.",
    "release": "The report is released. The client gets it within minutes, if nothing stands in its way.",
    "reject": "The report is rejected. The audit is made again.",
    "seen": "It is marked as seen.",
    "address": (
        "The address is corrected. From now on every mail goes there; a report that was sent already goes out again."
    ),
}
SETTLED = "The lost order is off your list."
CLOSED = "The order is closed by your word, and nothing more happens in it. Nothing was given back by that."
NEW_LINK = "The client gets a new link to his report within minutes, if nothing stands in its way."
TAKEN = "The order is taken. Its number is {number}."
TAKEN_BEFORE = "This order was here already. Its number is {number}, and nothing was changed."
FINISHED = "This order is finished: {stands}. Nothing was taken or changed."
A_NEW_ONE = " For a new audit send a new order, with a new order id."
CANCELLED = "The client's wish to cancel is written down."
CANCELLED_BEFORE = "The client's wish to cancel was written down before."
STANDS = " Where it stands now: {stands}."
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
    "STOP_FILE_NOT_UNDERSTOOD": (
        "The emergency switch names something that is no order, or cannot be read. So every order is stopped."
    ),
    "A_SERVICE_IS_SILENT": "A service has not answered for an hour or more, and an order waits for it.",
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
