"""What kind of thing a cause is that Andre is told (ADR 0056, "Alerts")."""

from __future__ import annotations

# It happened, and stays true: it is told also when nothing about it is seen any more.
ONCE = frozenset(
    {
        "STORE_CANNOT_BE_READ",
        "REFUSAL_NOT_SENT",
        "REMINDER_NOT_SENT",
        "NOTICE_NOT_SENT",
        "STOP_NOT_SENT",
        "ORDERS_REFUSED",
        "RESTORED",
        "WIPED_FILES_CAME_BACK",
        "CLOCK_UNSURE",
        "CHARGED_BACK",
        "ALL_MONEY_BACK",
        "BANK_TOOK_IT_BACK",
        "PROVIDER_IS_BACK",
        "LEDGER_IS_BACK",
        "DISK_IS_BACK",
    }
)
# These of the desk happen, and are over at once: each day on which one happens is told. Every other desk cause stands
# until it is cleared.
EVENTS = frozenset({"ORDERS_REFUSED", "WIPED_FILES_CAME_BACK", "LEDGER_IS_BACK", "DISK_IS_BACK"})
# They are about the state an order is in, so they end with it.
OF_THE_STATE = frozenset({"CONTRACT_IS_AWAITED", "INVOICE_NEEDS_ANDRE", "REPORT_NEEDS_ANDRE", "AUDIT_TAKES_LONG"})
# Money that moved once more is another thing, also when the word for it is the same.
OF_THE_MONEY = frozenset(
    {
        "PARTLY_TAKEN_BACK",
        "PART_OF_THE_MONEY",
        "EXTRA_MONEY_IS_WITH_US",
        "CHARGED_BACK",
        "ALL_MONEY_BACK",
        "BANK_TOOK_IT_BACK",
    }
)
