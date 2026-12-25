"""The audit job's states, and the ONE table that says what each event does in each state (ADR 0056; design of
Dec 24 2026, section 1). Data only: the worker acts by this table and by nothing else, so a pair that is not in it
cannot happen silently (``outcome`` raises, and the test walks every pair).

An event is what one look at a job found out. There are four answers to an event:
- ``Move(to)``: the job goes to that state or end;
- ``Hold(code)``: a flag on top of the state. Nothing goes out while it stands;
- ``Stay(why)``: nothing changes; ``alert`` says that Andre hears of it;
- ``Refuse(code)``: the act is not possible here, and whoever asked is told so.
"""

from __future__ import annotations

from dataclasses import dataclass

TAKEN, CONTRACT, CLEARANCE, ACCESS, INVOICE = "TAKEN", "CONTRACT", "CLEARANCE", "ACCESS", "INVOICE"
PAYMENT, AUDIT, DOCUMENT, RELEASE, DELIVERY = "PAYMENT", "AUDIT", "DOCUMENT", "RELEASE", "DELIVERY"
DELIVERED, CLOSING, REFUND_DUE = "DELIVERED", "CLOSING", "REFUND_DUE"
STATES = (
    TAKEN,
    CONTRACT,
    CLEARANCE,
    ACCESS,
    INVOICE,
    PAYMENT,
    AUDIT,
    DOCUMENT,
    RELEASE,
    DELIVERY,
    DELIVERED,
    CLOSING,
    REFUND_DUE,
)
DONE, CLOSED_UNPAID, REFUNDED = "DONE", "CLOSED_UNPAID", "REFUNDED"
CHARGED_BACK, CLOSED_BY_ANDRE = "CHARGED_BACK", "CLOSED_BY_ANDRE"
ENDS = (DONE, CLOSED_UNPAID, REFUNDED, CHARGED_BACK, CLOSED_BY_ANDRE)

# What one look can find. The order is the order they are judged in: a person's word and the money come before the gate.
EV_STOP, EV_STOP_PAID, EV_REJECT = "stop", "stop_paid", "reject"
EV_CLOSE = "close"  # Andre ends an order that is being closed or waits for its refund, whatever others say
EV_ADDRESS = "new_address"
EV_CHARGED_BACK, EV_ALL_BACK, EV_PART_BACK = "charged_back", "all_back", "part_back"
EV_DISPUTE, EV_MONEY_HELD, EV_MONEY_ARRIVED = "dispute_open", "money_held", "money_arrived"
EV_CANCEL, EV_CANCEL_PAID = "cancel", "cancel_paid"
EV_KILLED, EV_NOT_ALLOWED, EV_DEADLINE = "killed", "not_allowed", "deadline"
EV_YES, EV_CANNOT, EV_SILENT = "yes", "cannot", "silent_a_day"
EV_NO_AUDIT = "no_audit"  # this store cannot be read: found out before there is an invoice
EVENTS = (
    EV_STOP,
    EV_STOP_PAID,
    EV_CLOSE,
    EV_REJECT,
    EV_ADDRESS,
    EV_CHARGED_BACK,
    EV_ALL_BACK,
    EV_PART_BACK,
    EV_DISPUTE,
    EV_MONEY_HELD,
    EV_MONEY_ARRIVED,
    EV_CANCEL,
    EV_CANCEL_PAID,
    EV_KILLED,
    EV_NOT_ALLOWED,
    EV_DEADLINE,
    EV_YES,
    EV_CANNOT,
    EV_SILENT,
    EV_NO_AUDIT,
)
# what the client's money did: whatever such an event does to an order, Andre hears of it
MONEY_EVENTS = (EV_CHARGED_BACK, EV_ALL_BACK, EV_PART_BACK, EV_DISPUTE, EV_MONEY_HELD)


@dataclass(frozen=True)
class Move:
    to: str


@dataclass(frozen=True)
class Hold:
    code: str


@dataclass(frozen=True)
class Stay:
    why: str
    alert: bool = False


@dataclass(frozen=True)
class Refuse:
    code: str


Outcome = Move | Hold | Stay | Refuse

_KILLED = Hold("KILL_SWITCH")
_SILENT = Hold("PROVIDER_SILENT")
_NOT_ALLOWED = Hold("NOT_ALLOWED")
_NOT_HERE = Refuse("NOT_IN_THIS_STATE")
_NO_MONEY_YET = Stay("no invoice is looked at in this state")
_NO_DEADLINE = Stay("this state has no deadline")
_WISH = Stay("a paid client wants to cancel: Andre decides", alert=True)
_NEXT_MAIL = Stay("used from the next message on")
_ALREADY = Stay("already on its way out")
_STOPPED = Stay("it is stopped already; to end it is an act of its own")


def _before_money(to: str, cannot: Outcome, deadline: Outcome, not_allowed: Outcome) -> dict[str, Outcome]:
    return {
        EV_STOP: Move(CLOSING),
        EV_STOP_PAID: Move(CLOSING),
        EV_REJECT: _NOT_HERE,
        EV_ADDRESS: _NEXT_MAIL,
        EV_CHARGED_BACK: _NO_MONEY_YET,
        EV_ALL_BACK: _NO_MONEY_YET,
        EV_PART_BACK: _NO_MONEY_YET,
        EV_DISPUTE: _NO_MONEY_YET,
        EV_MONEY_HELD: _NO_MONEY_YET,
        EV_MONEY_ARRIVED: _NO_MONEY_YET,
        EV_CANCEL: Move(CLOSING),
        EV_CANCEL_PAID: Move(CLOSING),
        EV_KILLED: _KILLED,
        EV_NOT_ALLOWED: not_allowed,
        EV_DEADLINE: deadline,
        EV_YES: Move(to),
        EV_CANNOT: cannot,
        EV_SILENT: _SILENT,
    }


def _with_money(to: str, cannot: Outcome, reject: Outcome = _NOT_HERE) -> dict[str, Outcome]:
    return {
        EV_STOP: Move(REFUND_DUE),
        EV_STOP_PAID: Move(REFUND_DUE),
        EV_REJECT: reject,
        EV_ADDRESS: _NEXT_MAIL,
        EV_CHARGED_BACK: Move(CHARGED_BACK),
        EV_ALL_BACK: Move(REFUND_DUE),
        EV_PART_BACK: Hold("PARTLY_TAKEN_BACK"),
        EV_DISPUTE: Hold("DISPUTE_OPEN"),
        EV_MONEY_HELD: Hold("MONEY_HELD"),
        EV_MONEY_ARRIVED: Stay("the order is paid already"),
        EV_CANCEL: _WISH,
        EV_CANCEL_PAID: _WISH,
        EV_KILLED: _KILLED,
        EV_NOT_ALLOWED: _NOT_ALLOWED,
        EV_DEADLINE: _NO_DEADLINE,
        EV_YES: Move(to),
        EV_CANNOT: cannot,
        EV_SILENT: _SILENT,
    }


_TOO_EARLY = Stay("Compliance is not asked in this state")
TABLE: dict[str, dict[str, Outcome]] = {
    TAKEN: _before_money(CONTRACT, Hold("ORDER_FILE_GONE"), _NO_DEADLINE, _TOO_EARLY),
    CONTRACT: _before_money(CLEARANCE, Hold("CONTRACT_DOES_NOT_FIT"), Move(CLOSING), _TOO_EARLY),
    CLEARANCE: _before_money(ACCESS, _NOT_ALLOWED, _NO_DEADLINE, _NOT_ALLOWED),
    ACCESS: _before_money(INVOICE, Hold("ACCESS_REFUSED"), Move(CLOSING), _NOT_ALLOWED),
    INVOICE: _before_money(PAYMENT, Hold("INVOICE_REFUSED"), _NO_DEADLINE, _NOT_ALLOWED),
    PAYMENT: {
        **_with_money(AUDIT, Hold("PAGE_REFUSED")),
        EV_STOP: Move(CLOSING),
        EV_CANCEL: Move(CLOSING),
        EV_DEADLINE: Move(CLOSING),
        EV_MONEY_ARRIVED: Stay("seen; the gate says when it is complete"),
    },
    AUDIT: _with_money(DOCUMENT, Hold("AUDIT_CANNOT")),
    DOCUMENT: _with_money(RELEASE, Hold("REPORT_REFUSED")),
    RELEASE: _with_money(DELIVERY, Hold("RELEASE_DOES_NOT_FIT"), reject=Move(AUDIT)),
    DELIVERY: _with_money(DELIVERED, Hold("DELIVERY_REFUSED")),
    DELIVERED: {
        **dict.fromkeys((EV_STOP, EV_STOP_PAID, EV_REJECT), _NOT_HERE),
        EV_ADDRESS: Move(DELIVERY),  # it went to a wrong address: the old link is ended, all gates are asked again
        **dict.fromkeys(
            (EV_CHARGED_BACK, EV_ALL_BACK, EV_PART_BACK, EV_DISPUTE, EV_MONEY_HELD),
            Stay("the report is with the client; the money is Andre's matter", alert=True),
        ),
        EV_MONEY_ARRIVED: Stay("the order is paid already"),
        **dict.fromkeys((EV_CANCEL, EV_CANCEL_PAID), Stay("the report is delivered", alert=True)),
        EV_KILLED: _KILLED,
        EV_NOT_ALLOWED: Stay("nothing more is read or sent", alert=True),
        EV_DEADLINE: _NO_DEADLINE,
        EV_YES: Move(DONE),
        EV_CANNOT: Hold("CLEANUP_REFUSED"),
        EV_SILENT: _SILENT,
    },
    CLOSING: {
        EV_STOP: _STOPPED,
        **dict.fromkeys((EV_CANCEL, EV_CANCEL_PAID), _ALREADY),
        EV_STOP_PAID: Move(REFUND_DUE),
        EV_REJECT: _NOT_HERE,
        EV_ADDRESS: _NOT_HERE,
        **dict.fromkeys(
            (EV_CHARGED_BACK, EV_ALL_BACK, EV_PART_BACK, EV_DISPUTE, EV_MONEY_HELD, EV_MONEY_ARRIVED), Move(REFUND_DUE)
        ),
        EV_KILLED: _KILLED,
        EV_NOT_ALLOWED: _ALREADY,
        EV_DEADLINE: _NO_DEADLINE,
        EV_YES: Move(CLOSED_UNPAID),
        EV_CANNOT: Hold("CLOSING_REFUSED"),
        EV_SILENT: _SILENT,
    },
    REFUND_DUE: {
        **dict.fromkeys((EV_STOP, EV_STOP_PAID), _STOPPED),
        EV_REJECT: _NOT_HERE,
        EV_ADDRESS: _NOT_HERE,
        EV_CHARGED_BACK: Move(CHARGED_BACK),
        EV_ALL_BACK: Move(REFUNDED),
        **dict.fromkeys((EV_PART_BACK, EV_DISPUTE), Stay("not all of it is back yet", alert=True)),
        EV_MONEY_HELD: Stay("held by Compliance: no refund is suggested", alert=True),
        EV_MONEY_ARRIVED: Stay("that is why the job is here"),
        **dict.fromkeys((EV_CANCEL, EV_CANCEL_PAID), _ALREADY),
        EV_KILLED: _KILLED,
        EV_NOT_ALLOWED: Stay("Compliance says no: no refund is suggested", alert=True),
        EV_DEADLINE: _NO_DEADLINE,
        EV_YES: _NOT_HERE,
        EV_CANNOT: Hold("CLOSING_REFUSED"),
        EV_SILENT: _SILENT,
    },
}


for _state, _row in TABLE.items():
    _row[EV_NO_AUDIT] = Move(CLOSING) if _state in (ACCESS, INVOICE) else _NOT_HERE
    # he takes it on himself; the invoice is still watched
    _row[EV_CLOSE] = Move(CLOSED_BY_ANDRE) if _state in (CLOSING, REFUND_DUE) else _NOT_HERE


class NoSuchPair(LookupError):
    """A programming error: a state and an event the table does not answer."""


def outcome(state: str, event: str) -> Outcome:
    try:
        return TABLE[state][event]
    except KeyError:
        raise NoSuchPair(f"{state} / {event}") from None


def allowed_moves() -> frozenset[tuple[str, str]]:
    return frozenset((s, o.to) for s, row in TABLE.items() for o in row.values() if isinstance(o, Move))
