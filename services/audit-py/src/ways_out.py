"""No wait without an end that a person sees (red team round 2, condition G4). For each hold and each cause of
waiting: what has to happen, how soon the job looks again by itself, and which act of Andre ends it whatever the
others do.

Andre is told of each of them once a day (``alert`` records; sending them comes with the mail part). A test walks
every state with every cause and shows that the act named here really ends the job."""

from __future__ import annotations

from dataclasses import dataclass

import states as st

HOUR, DAY = "within the hour, after a day within six hours", "once a day"
SOON = "within ten minutes, later like the others"
LONG = "within six hours"


@dataclass(frozen=True)
class Way:
    needs: str  # what ends it by itself
    again: str  # when the job looks again
    who: str = ""  # for what is left after an end: whose it is


HOLDS = {
    "KILL_SWITCH": Way("the switch is set back", HOUR),
    "PROVIDER_SILENT": Way("the service that is named answers", HOUR),
    "NOT_ALLOWED": Way("Compliance says ALLOW", HOUR),
    "CONTRACT_DOES_NOT_FIT": Way("Legal holds an acceptance that fits the order", HOUR),
    "ACCESS_REFUSED": Way("the client connects the right store or site; then continue", HOUR),
    "INVOICE_REFUSED": Way("Andre settles it at Finance; then continue", HOUR),
    "PAGE_REFUSED": Way("Andre settles it at Finance; then continue", HOUR),
    "AUDIT_CANNOT": Way("the cause is gone; then continue", HOUR),
    "REPORT_REFUSED": Way("the cause is gone; then continue", HOUR),
    "RELEASE_DOES_NOT_FIT": Way("Andre looks at the present report", HOUR),
    "DELIVERY_REFUSED": Way("continue makes a new link and a new mail; or a corrected address", HOUR),
    "PARTLY_TAKEN_BACK": Way("Finance says yes again", HOUR),
    "DISPUTE_OPEN": Way("the dispute is decided", HOUR),
    "MONEY_HELD": Way("Andre releases the payment at Finance, once Compliance allows the client", HOUR),
    "CLEANUP_REFUSED": Way("Finance is clear again; at the latest the last day of keeping", HOUR),
    "CLOSING_REFUSED": Way("Finance is clear again", HOUR),
}
WAITS = {
    "CLOCK_UNSURE": Way("the clock of this machine and the ledger agree again", SOON),
    "CONTRACT_IS_AWAITED": Way("the client accepts; at the latest day 14", SOON),
    "INVOICE_NEEDS_ANDRE": Way("Andre approves or voids the draft at Finance", SOON),
    "INVOICE_NOT_KNOWN": Way("Finance says whether there is an invoice", HOUR),
    "INVOICE_IS_TO_BE_VOIDED": Way("Andre voids the invoice at Finance", SOON),
    "PAYMENT_NOT_COMPLETE": Way("Finance says that all of it is here", SOON),
    "MONEY_ON_ITS_WAY": Way("the payment arrives or fails", SOON),
    "MONEY_UNCLEAR": Way("Andre settles it at Finance", HOUR),
    "ADDRESS_NEEDS_NEW_PAGE": Way("Finance closes the old page and gives a new one", HOUR),
    "PAGE_NOT_CLOSED": Way("Finance closes the open payment page, or Stripe ends it after 23 hours", HOUR),
    "SECOND_PAYMENT_ON_ITS_WAY": Way("the second payment fails; or it arrives, and Andre refunds it at Stripe", SOON),
    "PAYMENT_PAGE_NOT_GIVEN": Way("the client pressed and got no page: the next press that gets one; look at Finance", SOON),
    "RULES_NOT_IN_FORCE": Way("Andre approves Finance's rules", SOON),
    "CARD_DISABLED": Way("Finance takes cards again (FIN_CARD_PREPAYMENTS)", SOON),
    "INVOICE_STAYS_ISSUED": Way(
        "Andre voids it at Finance; one that had a payment page only with close_pages (ADR 0061)", DAY, "Andre"
    ),
    "AUDIT_TAKES_LONG": Way("the audit ends", SOON),
    "NEEDS_ANDRE": Way("Andre does his part at the service that is named", SOON),
    "REPORT_NEEDS_ANDRE": Way("Andre releases or rejects the report", SOON),
    "REMINDER_NOT_SENT": Way("nothing: the next reminder has its own day", SOON),
    "REFUND_IS_DUE": Way("Andre refunds at Stripe", SOON),
    "NO_REFUND_NOW": Way("Compliance, a dispute or a payment under way is settled", SOON),
    "ACCESS_IS_TO_BE_REMOVED": Way("Andre removes the store connection", DAY),
    "MONEY_MOVED_AFTER_THE_END": Way("Andre has seen it", DAY),
    "LAST_DAY_NEAR": Way("the last day of keeping", DAY),
    "FILES_NOT_DELETED": Way("the disk lets the files go", HOUR),
    "WIPED_FILES_CAME_BACK": Way("nothing: they are deleted again", HOUR),
    # detection's words for a store that cannot be read now, and the orchestrator's one
    "OUR_RULE_IS_OVER": Way("Andre renews the rule at Compliance (runbook, step H)", HOUR),
    "AUDIT_CHECKS_OFF": Way("Andre has the checks of the audit switched on at detection", HOUR),
    "ORCHESTRATOR_REFUSED": Way("Andre has the desk's token for the scanner set right", HOUR),
    "ORCHESTRATOR_NOT_BY_THE_EDGE": Way("Andre has the scanner's public address set at the desk", HOUR),
    "DRY_RUN_OFF": Way("Andre has the scanner's own test switched on (ORCHESTRATOR_DRY_RUN=1)", HOUR),
    "LEDGER_REFUSED": Way("Andre has the scanner's ledger token set right", HOUR),
    "LEDGER_ROUTE_REFUSED": Way("Andre has the scanner's rights at the ledger set right", HOUR),
    "LEDGER_BROKEN": Way("the ledger's records are looked at: its chain does not hold", HOUR),
    "LEDGER_UNREADABLE": Way("Andre has the scanner's ledger address set right", HOUR),
    "DETECTION_REFUSED": Way("Andre has the scanner's signing key set as detection has it", HOUR),
    "DETECTION_ROUTE_REFUSED": Way("a detection that opens every check to the scanner is put in place", HOUR),
    "DETECTION_UNREADABLE": Way("scanner and detection of the same version are put in place", HOUR),
    "PORTAL_PAGES_OFF": Way("Andre has the portal's three report settings set (PORTAL_REPORT_*)", HOUR),
    "PORTAL_LINK_KEY_DIFFERS": Way("Andre has the portal's link key set as the desk has it", HOUR),
    "PORTAL_CANNOT_ASK_THE_DESK": Way("Andre has the desk's address and token set right at the portal", HOUR),
    "STRIPE_IS_OFF": Way("Andre has Stripe switched on at Finance", HOUR),
    "STRIPE_RETURN_ADDRESS_WRONG": Way("Andre has Finance's two return addresses set to the portal's page", HOUR),
    "STRIPE_EVENTS_REFUSED": Way("the endpoint's own secret is set at Finance, and Stripe's next event comes", HOUR),
    "STRIPE_EVENTS_SILENT": Way("the endpoint at Stripe is set right, and Stripe's next event comes", HOUR),
    "PAYMENT_METHODS_REFUSED": Way("the client gives the right to read how an order was paid", LONG),
    "COUNT_NOT_EXACT": Way("Shopify gives an exact number of orders", HOUR),
    "CONNECTIONS_NOT_CONFIGURED": Way("Andre has detection's list of connections set up", HOUR),
    "STORE_CANNOT_BE_READ": Way("nothing: the order is closed before any money, and the client is told", SOON),
    "STORE_REFUSED_AT_PAYMENT": Way(
        "Andre stops the order; or a new press finds the store in order; at the latest day 14", SOON
    ),
    "STORE_NOT_CHECKED_AT_PAYMENT": Way("the client presses again and detection answers", SOON),
    "SITE_CANNOT_BE_READ": Way("nothing: the order is closed before any money, and the client is told", SOON),
    "SITE_REFUSAL_NOT_SENT": Way("nothing: Andre tells the client that his site cannot be audited", SOON),
    "SITE_REFUSED_AT_PAYMENT": Way(
        "Andre stops the order; or a new press finds the site in order; at the latest day 14", SOON
    ),
    "SITE_NOT_CHECKED_AT_PAYMENT": Way("the client presses again and seo-py answers", SOON),
    "SITE_REFUSES_US": Way("the client lets our crawler in; at the latest day 14", LONG),
    "SITE_ROBOTS_KEEPS_US_OUT": Way("the client lets our crawler in; at the latest day 14", LONG),
    "SITE_DOES_NOT_ANSWER": Way("the site answers; at the latest day 14", HOUR),
    "SITE_LEADS_ELSEWHERE": Way("the address leads to the site itself; then continue", HOUR),
    "SITE_NOT_THIS_CLIENTS": Way("Andre corrects whose site it is at seo-py; then continue", HOUR),
    "SITE_NOT_SET_UP": Way("Andre sets the client up at seo-py: site, Finance client", HOUR),
    "SITE_AUDITS_OFF": Way("Andre releases the capability checks at seo-py", HOUR),
    "CRAWLER_NOT_SEEN": Way("the crawler asks seo-py for work again", HOUR),
    "FINANCE_NOT_CONFIGURED": Way("Andre has seo-py's settings for Finance set", HOUR),
    "COMPLIANCE_NOT_CONFIGURED": Way("Andre has seo-py's settings for Compliance set", HOUR),
    "RUNNING": Way("the crawl ends and is judged", SOON),
    "REFUSAL_NOT_SENT": Way("nothing: Andre tells the client that his store cannot be audited", SOON),
    "STORE_READ_NOT_FINISHED": Way("the read of a big store goes on by itself", SOON),
    "STORE_SYNC_IN_PROGRESS": Way("the other read of this store ends", SOON),
    "STORE_SYNC_CAPACITY": Way("one of the other reads ends", SOON),
    "SCAN_IN_PROGRESS": Way("the other scan ends", SOON),
    "STORE_READS_DISABLED": Way("Andre sets detection's kill switch back", HOUR),
    "NOT_CONNECTED": Way("Andre registers the store connection again", HOUR),
    "COMPLIANCE_NOT_ACTIVATED": Way("Compliance activates the client for detection", HOUR),
    "STORE_CONFIG_INVALID": Way("Andre corrects detection's file of connections", HOUR),
    "STORE_CREDENTIAL_UNREADABLE": Way("Andre corrects the credential file at detection", HOUR),
    "STORE_BUDGET_EXHAUSTED": Way("the next UTC day begins", LONG),
    "STORE_AUTH_REFUSED": Way("the client gives a credential that his shop accepts", LONG),
    "STORE_SHOP_UNAVAILABLE": Way("the client's shop is open again", LONG),
    "STORE_SCOPE_MISSING": Way("the client gives the missing read right", LONG),
    "STORE_TOKEN_HAS_WRITE_SCOPE": Way("the client gives a credential that can only read", LONG),
    "STORE_TOKEN_EXCESS_SCOPE": Way("the client gives a credential with the named read rights only", LONG),
    "NOTICE_WAITS": Way("the mail provider answers", SOON),
    "NOTICE_NOT_SENT": Way("nothing: Andre tells the client that his audit takes longer", SOON),
    "ORDERS_REFUSED": Way("nothing: Andre looks at the orders", DAY),
}
OTHER = Way("Andre looks at the service that is named", HOUR)


def way(cause: str) -> Way:
    return HOLDS.get(cause) or WAITS.get(cause) or OTHER


def act(state: str, finding: bool = False) -> str | None:
    """The act that ends the job, or the waiting, also when nobody else ever answers."""
    if state in st.ENDS:
        return "seen" if finding else None
    if state == st.DELIVERED:
        return None  # the client has his report; the last day of keeping ends it
    return "stop with a reason" if state in (st.CLOSING, st.REFUND_DUE) else "stop"
