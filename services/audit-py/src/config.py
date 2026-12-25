"""The settings of the audit desk, from the environment. Every one that is missing or wrong gets a sentence that names
it and says what it is for, never its value; all are said at once, and the service does not start with one."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from settings import Settings

_SECRET, _ADDRESS = (
    re.compile(r"[\x21-\x7e]{32,512}\Z"),
    re.compile(r"[^\s@<>,;:\"]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,}\Z"),
)
_SENDER, _PRICE = re.compile(r"[^<>\r\n]{1,100} <([^<>]+)>\Z"), re.compile(r"[1-9][0-9]{0,6}\.[0-9]{2}\Z")
LOCAL = ("127.0.0.1", "localhost", "::1")

SECRETS = {
    "AUDIT_LEDGER_TOKEN": "this service's token at the ledger",
    "AUDIT_LEGAL_TOKEN": "Legal's service token",
    "AUDIT_LEGAL_CALLER_TOKEN": "this service's own token at Legal (audit_desk)",
    "AUDIT_COMPLIANCE_TOKEN": "Compliance's service token",
    "AUDIT_COMPLIANCE_CALLER_TOKEN": "this service's own token at Compliance (audit_desk)",
    "AUDIT_FINANCE_TOKEN": "Finance's service token",
    "AUDIT_FINANCE_CALLER_TOKEN": "this service's own token at Finance (audit_desk)",
    "AUDIT_ORCHESTRATOR_TOKEN": "the token for scans at the orchestrator",
    "AUDIT_PORTAL_TOKEN": "what the client portal shows here (its PORTAL_REPORT_TOKEN)",
    "AUDIT_LINK_KEY": "the key that marks clients' links (the portal's PORTAL_REPORT_LINK_KEY)",
    "AUDIT_SERVICE_TOKEN": "what callers of Andre's private routes show here",
    "AUDIT_ANDRE_APPROVAL_TOKEN": "Andre's own token",
}
SITE_SECRETS = {
    "AUDIT_SEO_TOKEN": "the SEO service's service token",
    "AUDIT_SEO_CALLER_TOKEN": "this service's own token at the SEO service (audit_desk)",
}
URLS = {
    "AUDIT_LEDGER_URL": "the ledger",
    "AUDIT_LEGAL_URL": "Legal",
    "AUDIT_COMPLIANCE_URL": "Compliance",
    "AUDIT_FINANCE_URL": "Finance",
    "AUDIT_DETECTION_URL": "detection",
    "AUDIT_ORCHESTRATOR_URL": "the orchestrator",
    "AUDIT_MAIL_URL": "the mail provider",
}
NUMBERS = {
    "AUDIT_LINK_DAYS": "link_days",
    "AUDIT_KEEP_DAYS": "keep_days",
    "AUDIT_LAST_DAYS": "last_days",
    "AUDIT_WARN_DAYS": "warn_days",
}


class WrongSettings(Exception):
    def __init__(self, sentences: list[str]):
        super().__init__(f"{len(sentences)} settings are missing or wrong")
        self.sentences = sentences


@dataclass(frozen=True)
class Config:
    data_dir: str
    bind: str
    port: int
    prices: dict[str, str]
    urls: dict[str, str]
    detection_key_id: str
    mail_from: str
    reply_to: str
    portal_origin: str
    andre: str
    settings: Settings
    secrets: dict[str, str] = field(repr=False)
    detection_key: str = field(repr=False)
    mail_key: str = field(repr=False)


def load(env: Mapping[str, str] | None = None) -> Config:
    env = os.environ if env is None else env
    wrong: list[str] = []

    def text(name: str, what: str) -> str:
        value = (env.get(name) or "").strip()
        if not value:
            wrong.append(f"{name} is not set. It is {what}.")
        elif "{{" in value:
            wrong.append(f"{name} holds a reference that was not filled in, not a value. It is {what}.")
            return ""
        return value

    def fits(name: str, value: str, ok: object, need: str) -> str:
        if value and not ok:
            wrong.append(f"{name} is wrong: it must be {need}.")
        return value

    secrets = {}
    for name, what in SECRETS.items():
        value = text(name, what)
        secrets[name] = fits(name, value, _SECRET.match(value), "32 to 512 printable characters without a space")
    key_id = text("AUDIT_DETECTION_KEY_ID", "the name of this service's key at detection")
    fits(
        "AUDIT_DETECTION_KEY_ID",
        key_id,
        re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", key_id),
        "small letters, digits, dots and dashes",
    )
    key = text("AUDIT_DETECTION_KEY", "this service's key at detection (audit_desk)")
    fits("AUDIT_DETECTION_KEY", key, re.fullmatch(r"[0-9a-f]{64}", key), "64 small hex characters")
    mail_key = text("AUDIT_MAIL_KEY", "the key at the mail provider")
    fits("AUDIT_MAIL_KEY", mail_key, re.fullmatch(r"[\x21-\x7e]{16,512}", mail_key), "16 to 512 printable characters")
    all_secret = {**secrets, "AUDIT_DETECTION_KEY": key, "AUDIT_MAIL_KEY": mail_key}
    for name, value in all_secret.items():
        twin = next((n for n, v in all_secret.items() if v == value and n != name), None)
        if value and twin and name < twin:
            wrong.append(f"{name} and {twin} are the same. Each secret must be its own.")

    urls = {name: _url(name, text(name, f"the address of {what}"), wrong) for name, what in URLS.items()}
    sender = text("AUDIT_MAIL_FROM", "who the mails come from, as: Name <address>")
    found = _SENDER.match(sender)
    fits("AUDIT_MAIL_FROM", sender, found and _ADDRESS.match(found[1]), "written as: Name <address>")
    reply_to = text("AUDIT_MAIL_REPLY_TO", "the mailbox whose mails somebody reads; clients answer there")
    fits("AUDIT_MAIL_REPLY_TO", reply_to, _ADDRESS.match(reply_to), "a mail address")
    andre = text("AUDIT_ANDRE_EMAIL", "where Andre gets his mails; without it he hears of nothing")
    fits("AUDIT_ANDRE_EMAIL", andre, _ADDRESS.match(andre), "a mail address")
    origin = _url("AUDIT_PORTAL_ORIGIN", text("AUDIT_PORTAL_ORIGIN", "the client portal's https:// address"), wrong)
    if origin and (not origin.startswith("https://") or origin.count("/") != 2):
        wrong.append("AUDIT_PORTAL_ORIGIN is wrong: it must be https:// and a name, without a path.")

    price = text("AUDIT_PRICE_STORE_AUDIT", "the price of the store audit, for example 750.00")
    fits("AUDIT_PRICE_STORE_AUDIT", price, _PRICE.match(price), "dollars and cents, as 750.00")
    prices = {"store_audit": price}
    if (env.get("AUDIT_PRICE_SITE_AUDIT") or "").strip():  # without a price no site audit is sold
        prices["site_audit"] = site_price = text("AUDIT_PRICE_SITE_AUDIT", "the price of the site audit")
        fits("AUDIT_PRICE_SITE_AUDIT", site_price, _PRICE.match(site_price), "dollars and cents, as 350.00")
        what = "the SEO service, which is needed because a price for site audits is set"
        urls["AUDIT_SEO_URL"] = _url("AUDIT_SEO_URL", text("AUDIT_SEO_URL", f"the address of {what}"), wrong)
        for name, what in SITE_SECRETS.items():
            value = text(name, what)
            secrets[name] = fits(name, value, _SECRET.match(value), "32 to 512 printable characters without a space")
            twin = next((n for n, v in {**all_secret, **secrets}.items() if v == value and n != name), None)
            if value and twin:
                wrong.append(f"{name} and {twin} are the same. Each secret must be its own.")

    folder = text("AUDIT_DATA_DIR", "the folder on the lasting disk where the desk keeps its log and files")
    if folder and not (os.path.isabs(folder) and Path(folder).is_dir() and os.access(folder, os.W_OK | os.X_OK)):
        wrong.append("AUDIT_DATA_DIR is wrong: it must be the full path of a folder that is there and can be written.")
    port = _whole(env, "AUDIT_PORT", 8490, 0, 65535, wrong)
    days = {}
    for name, attr in NUMBERS.items():
        if (env.get(name) or "").strip():
            days[attr] = _whole(env, name, 1, 1, 730, wrong)
    settings = Settings()
    if not any(s.split(" ")[0] in NUMBERS for s in wrong):
        try:
            settings = Settings(**days)
        except ValueError as e:
            wrong.append(f"The days do not fit together: {e}.")
    if wrong:
        raise WrongSettings(wrong)
    return Config(
        data_dir=folder,
        bind=(env.get("AUDIT_BIND_ADDR") or "127.0.0.1").strip(),
        port=port,
        prices=prices,
        urls=urls,
        detection_key_id=key_id,
        mail_from=sender,
        reply_to=reply_to,
        portal_origin=origin,
        andre=andre,
        settings=settings,
        secrets=secrets,
        detection_key=key,
        mail_key=mail_key,
    )


def _url(name: str, value: str, wrong: list[str]) -> str:
    if not value:
        return ""
    try:
        u = urlsplit(value)
        port_ok = u.port is None or u.port > 0
    except ValueError:
        u, port_ok = urlsplit(""), False
    if (
        not port_ok
        or u.scheme not in ("http", "https")
        or not u.hostname
        or u.query
        or u.fragment
        or u.username
        or u.password
    ):
        wrong.append(f"{name} is wrong: it must be an address like https://name.example, without a user, a ? or a #.")
    elif u.scheme == "http" and not (u.hostname in LOCAL or u.hostname.endswith(".railway.internal")):
        wrong.append(f"{name} is wrong: outside our private network it must begin with https://.")
    return value.rstrip("/")


def _whole(env: Mapping[str, str], name: str, default: int, low: int, high: int, wrong: list[str]) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    if not re.fullmatch(r"[0-9]{1,6}", raw) or not low <= int(raw) <= high:
        wrong.append(f"{name} is wrong: it must be a whole number from {low} to {high}.")
        return default
    return int(raw)
