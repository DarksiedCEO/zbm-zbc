"""The job with lane D's real files, links and portal route on one disk. The neighbours over the network: stand-ins."""

import asyncio
import json
from pathlib import Path

import pytest
from assemble import open_desk
from errors import Unavailable
from founder import FounderGate
from kept_files import CannotSay
from standins import (
    tap,
    ANDRE,
    PRICES,
    ComplianceS,
    DetectionS,
    FinanceS,
    Killed,
    LedgerS,
    LegalS,
    MailS,
    Neighbours,
    OrchestratorS,
    SeoS,
    SiteAudit,
    StoreAudit,
    World,
    order,
    private_texts,
)
from test_03_walks import STRAIGHT, mails

KEY, PORTAL = b"k" * 32, "p" * 32


class RealWorld(World):
    """Every write of the real parts is a place to die, before and after."""

    office = None

    def desk(self):
        self.close()
        audits = {
            "store_audit": StoreAudit(DetectionS(self), OrchestratorS(self)),
            "site_audit": SiteAudit(SeoS(self)),
        }
        near = Neighbours(LegalS(self), ComplianceS(self), FinanceS(self), MailS(self), None, None, audits)
        gate = FounderGate(ANDRE)
        self.office = o = open_desk(
            self.folder, LedgerS(self), near, gate, self.clock, PRICES, link_key=KEY, portal_token=PORTAL
        )
        for target, names in (
            (o.desk.log, ("write_pending", "append_prepared", "clear_pending")),
            (o.desk.near.files, ("put", "delete_job")),
            (o.desk.near.links, ("publish", "revoke", "forget")),
        ):
            for name in names:
                setattr(target, name, self._numbered(name, getattr(target, name)))
        return o.desk

    def close(self):
        if self.office:
            self.office.close()
            self.office = None

    def open(self, token):
        """What the portal gets for a link."""
        out = []

        async def receive():
            return {"type": "http.request", "body": json.dumps({"token": token, "opened": True}).encode()}

        async def send(message):
            out.append(message)

        scope = {
            "type": "http",
            "method": "POST",
            "path": "/audit/v1/portal/reports/open",
            "headers": [(b"authorization", f"Bearer {PORTAL}".encode())],
        }
        asyncio.run(self.office.portal(scope, receive, send))
        return out[0]["status"], out[1]["body"]


def life(w):
    for _ in range(10):
        try:
            desk = w.desk()
            job = desk.take(order())
            w.walk(desk, job)
            return desk, job
        except (Killed, Unavailable):
            pass
    raise AssertionError("never came to an end")


def left(w):
    return [p for d in ("jobs", "links") for p in Path(w.folder, d).rglob("*") if p.is_file()]


def test_the_client_opens_exactly_the_released_report_until_the_job_deletes_it(tmp_path):
    w = RealWorld(tmp_path / "d")
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to="RELEASE")
    j = desk.book.jobs[job]
    report = desk.near.files.get(job, "report", j.report_sha)
    w.walk(desk, job, to="DELIVERED")
    (mail,) = mails(w, "report_is_ready")
    assert w.open(mail["token"]) == (200, report)
    desk = w.desk()  # the link survives a restart
    assert w.open(mail["token"]) == (200, report) and w.open("x" * 66)[0] == 404
    text = Path(w.folder, "audit_log.jsonl").read_text() + repr(w.events)
    assert [p for p in [mail["token"], *private_texts(w)] if p in text] == []
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT and left(w) == [] and w.open(mail["token"])[0] == 404
    w.close()


def test_a_link_is_closed_for_the_portal_when_the_money_goes(tmp_path):
    w = RealWorld(tmp_path / "d")
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to="DELIVERY")
    w.always["mail.send"] = "lost"
    desk.tick()
    (mail,) = mails(w, "report_is_ready")
    assert w.open(mail["token"])[0] == 200
    w.take_back(w.invoice(desk, job), "charged_back")
    w.clock.advance(hours=2)
    desk.tick()
    assert desk.book.jobs[job].state == "CHARGED_BACK" and w.open(mail["token"]) == (404, b'{"final": true}')
    w.close()


def test_killed_at_every_write_of_the_real_parts_too(tmp_path):
    plain = RealWorld(tmp_path / "plain")
    life(plain)
    plain.close()
    for i in range(1, len(plain.points) + 1):
        if plain.points[i - 1].split(" ")[1] not in ("put", "delete_job", "publish", "revoke", "forget"):
            continue  # the other places are walked with the stand-ins in test_04
        w = RealWorld(tmp_path / str(i))
        w.kill_at = i
        desk, job = life(w)
        where = f"killed at {i}: {plain.points[i - 1]}"
        assert w.states_of(desk, job) == STRAIGHT and left(w) == [], where
        assert len(mails(w, "report_is_ready")) == 1 and len(w.invoices) == 1, where
        w.close()


def test_a_mail_refused_then_continue_gives_a_new_link_and_ends_the_old_one(tmp_path):
    w = RealWorld(tmp_path / "d")
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to="DELIVERY")
    w.faults["mail.send"] = ["lost", "no ADDRESS_REFUSED"]
    for _ in range(3):
        desk.tick()
        w.clock.advance(hours=1)
    assert desk.book.jobs[job].hold_detail == "ADDRESS_REFUSED"
    tap(desk, "continue", job, desk.book.jobs[job].n)
    desk.tick()
    old, new = [m["token"] for m in mails(w, "report_is_ready")]
    assert w.open(old)[0] == 404 and w.open(new)[0] == 200 and desk.book.jobs[job].state == "DELIVERED"
    w.close()


def test_a_second_office_on_the_folder_and_a_failed_start(tmp_path):
    w = RealWorld(tmp_path / "d")
    w.desk().take(order())
    other = RealWorld(tmp_path / "d")
    with pytest.raises(CannotSay):
        other.desk()
    w.close()
    with pytest.raises(Exception, match="NOT_KNOW"):  # another ledger: refused, and the folder is free again
        other.desk()
    w.desk()
    w.close()
