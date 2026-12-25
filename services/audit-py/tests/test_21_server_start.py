"""The settings and the real start of the program (``config.py``, ``serve.py``)."""

import json
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import config
import plain_words
import pytest
import serve
from errors import BrokenLog
from standins import World, order
from test_03_walks import at
from worker import sow_number

HERE = Path(__file__).parent


def good(tmp_path) -> dict:
    env = {name: f"value-of-{name.lower()}-0123456789-0123456789" for name in config.SECRETS}
    env |= {name: "https://x.example.com" for name in config.URLS}
    return env | {
        "AUDIT_LEDGER_URL": "http://ledger.railway.internal:8090",
        "AUDIT_DETECTION_KEY_ID": "audit-a",
        "AUDIT_DETECTION_KEY": "5a" * 32,
        "AUDIT_MAIL_KEY": "mail-key-0123456789",
        "AUDIT_MAIL_FROM": "Z Best Media <audit@example.com>",
        "AUDIT_MAIL_REPLY_TO": "answers@example.com",
        "AUDIT_ANDRE_EMAIL": "andre@example.com",
        "AUDIT_PORTAL_ORIGIN": "https://portal.example.com",
        "AUDIT_PRICE_STORE_AUDIT": "750.00",
        "AUDIT_DATA_DIR": str(tmp_path),
    }


def wrong(env) -> list[str]:
    with pytest.raises(config.WrongSettings) as e:
        config.load(env)
    return e.value.sentences


def test_good_settings(tmp_path):
    c = config.load(good(tmp_path))
    assert (c.port, c.bind, c.prices, c.settings.link_days) == (8490, "127.0.0.1", {"store_audit": "750.00"}, 30)
    c = config.load({**good(tmp_path), "AUDIT_LINK_DAYS": "10", "AUDIT_KEEP_DAYS": "20", "AUDIT_PORT": "0"})
    assert (c.settings.link_days, c.settings.keep_days, c.port) == (10, 20, 0)
    shown = repr(c)
    assert not any(v in shown for k, v in good(tmp_path).items() if k in config.SECRETS or k.endswith("_KEY"))


def test_every_setting_that_is_missing_is_named_with_what_it_is_for(tmp_path):
    env = good(tmp_path)
    for name in env:
        for value in (None, "", "  ", "${{ x.Y }}"):
            said = wrong({k: v for k, v in env.items() if k != name} | ({} if value is None else {name: value}))
            assert len(said) == 1 and said[0].startswith(name + " ") and said[0].endswith("."), (name, value, said)
    assert len(wrong({})) == len(env)  # all at once, not one after the other


@pytest.mark.parametrize(
    "name, value",
    [
        ("AUDIT_LEDGER_TOKEN", "short"),
        ("AUDIT_LINK_KEY", "with a space " * 5),
        ("AUDIT_SERVICE_TOKEN", "x" * 513),
        ("AUDIT_DETECTION_KEY", "5A" * 32),
        ("AUDIT_DETECTION_KEY_ID", "Audit"),
        ("AUDIT_MAIL_KEY", "short"),
        ("AUDIT_FINANCE_URL", "ftp://x.example.com"),
        ("AUDIT_FINANCE_URL", "http://x.example.com"),
        ("AUDIT_FINANCE_URL", "https://user:secretpass@x.example.com"),
        ("AUDIT_FINANCE_URL", "https://x.example.com?a=secretpass"),
        ("AUDIT_FINANCE_URL", "https://x.example.com:99999"),
        ("AUDIT_FINANCE_URL", "https://[x"),
        ("AUDIT_MAIL_FROM", "audit@example.com"),
        ("AUDIT_MAIL_FROM", "A <nobody>"),
        ("AUDIT_MAIL_REPLY_TO", "nobody"),
        ("AUDIT_ANDRE_EMAIL", "andre@"),
        ("AUDIT_PORTAL_ORIGIN", "https://portal.example.com/x"),
        ("AUDIT_PORTAL_ORIGIN", "http://localhost"),
        ("AUDIT_PRICE_STORE_AUDIT", "750"),
        ("AUDIT_PRICE_STORE_AUDIT", "0.00"),
        ("AUDIT_PRICE_SITE_AUDIT", "350.00"),
        ("AUDIT_DATA_DIR", "relative"),
        ("AUDIT_DATA_DIR", "/nowhere/at/all"),
        ("AUDIT_PORT", "x"),
        ("AUDIT_PORT", "70000"),
        ("AUDIT_KEEP_DAYS", "0"),
        ("AUDIT_KEEP_DAYS", "91"),
        ("AUDIT_LINK_DAYS", "1e1"),
        ("AUDIT_LAST_DAYS", "30"),
    ],
)
def test_a_wrong_setting_gets_one_sentence_that_never_shows_its_value(tmp_path, name, value):
    said = wrong({**good(tmp_path), name: value})
    assert len(said) == 1 and said[0].endswith(".")
    assert name in said[0] or "days" in said[0]
    assert (len(value) < 7 or value not in said[0]) and "secretpass" not in said[0]


def test_two_secrets_that_are_the_same_are_refused(tmp_path):
    env = good(tmp_path)
    (said,) = wrong({**env, "AUDIT_ANDRE_APPROVAL_TOKEN": env["AUDIT_SERVICE_TOKEN"]})
    assert "AUDIT_ANDRE_APPROVAL_TOKEN and AUDIT_SERVICE_TOKEN are the same" in said
    assert env["AUDIT_SERVICE_TOKEN"] not in said


def test_the_real_program_from_a_failed_start_to_a_clean_stop(tmp_path):
    r = subprocess.run(
        [sys.executable, "-B", str(HERE / "serve_program.py"), str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=400,
    )
    assert r.returncode == 0, r.stderr[-2000:]
    seen = json.loads(r.stdout)
    code, said = seen["nothing_set"]
    assert (
        code == 2
        and said.count("\n- ") == 28
        and "AUDIT_LEDGER_URL is not set. It is the address of the ledger." in said
    )
    assert seen["health"][0] == 200 and seen["health"][1]["ok"] and seen["health"][1]["says"] == "The audit desk works."
    assert seen["new"][0] == 0 and "AJ-" in seen["new"][1] and seen["waits_for_contract"]
    assert seen["second"][0] == 3 and "cannot be used" in seen["second"][1]
    assert seen["stopped"] == seen["stopped_again"] == 143
    assert seen["reaches_the_invoice"] and seen["measured"], seen["log"]
    assert seen["portal"] == [404, {"final": False}]
    assert "did not come with your sign-in" in seen["wrong_token"]
    assert seen["guesses"] == [401] * 10 + [429] * 2
    assert seen["stop"][0] == 0 and "The order is stopped" in seen["stop"][1] and seen["closing"], seen["stop"]
    assert any("agreement" in s for s in seen["mails_to_andre"])
    night = seen["owner"]
    assert night["at_first"]["resting"] and night["at_first"]["ok"] and night["quiet"], night
    assert night["proved"][0] == 200 and night["proved"][1]["status"] == "green", night
    assert "resting" not in night["open"] and night["resumed"]["ready_for_backup"] is False
    assert night["paused"]["ready_for_backup"] and night["still_whole"] == "green"
    assert night["code"] == 143 and night["receipt"].get("service_closed") is True, night
    assert seen["empty_under_the_owner"][0] == 2 and "Restore it first" in seen["empty_under_the_owner"][1]
    assert "AUDIT_RESTORED_SET" in seen["new_disk"][1]
    assert seen["new_disk"][0] == 3 and "older copy, or a new disk" in seen["new_disk"][1]
    assert seen["secrets_shown"] == []


# ---- health, the switch, and a worker that fails
def server(w, **kw):
    desk = w.desk()
    return serve.Server(SimpleNamespace(desk=desk, close=desk.close, portal=None), None, **kw), desk


def test_health_says_in_words_what_is_wrong_and_asks_for_a_restart_only_when_it_helps(tmp_path):
    w = World(tmp_path / "d")
    s, desk = server(w)
    s._thread = threading.current_thread()  # it lives
    assert s.health() == (
        200,
        {
            "ok": True,
            "service": "audit-py",
            "says": "The audit desk works.",
            "code": None,
            "restart": False,
            "ledger": None,
            "open": 0,
        },
    )
    w.clock.at = w.clock.at.replace(year=2030)
    status, said = s.health()
    assert status == 200 and said["ok"] is False and "clock" in said["says"]
    w.clock.at = w.clock.true
    w.clock.advance(minutes=30)
    assert s.health()[0] == 503 and s.health()[1]["restart"]


def test_a_worker_that_dies_or_finds_its_log_broken(tmp_path):
    s, desk = server(World(tmp_path / "a"), tick_s=0.01)
    rounds = []

    def tick():
        rounds.append(1)
        if len(rounds) < 3:
            raise RuntimeError("private words")
        raise BrokenLog("THE_LEDGER_KNOWS_MORE_THAN_THIS_DISK")

    desk.tick = tick
    s.start()
    s._thread.join(10)
    assert len(rounds) == 3  # one failed round does not end it; a broken log does
    status, said = s.health()
    assert status == 200 and said["ok"] is False and "older copy" in said["says"] and said["restart"] is False
    s, desk = server(World(tmp_path / "b"))
    s.start = None
    s._thread = threading.Thread(target=print)
    assert s.health()[0] == 503


def test_a_stop_waits_for_the_look_that_runs_and_then_closes(tmp_path, monkeypatch):
    monkeypatch.setattr(serve, "LAST_LOOK_S", 5)
    s, desk = server(World(tmp_path / "d"), tick_s=0.01)
    inside, go_on, order_of = threading.Event(), threading.Event(), []

    def tick():
        inside.set()
        go_on.wait(5)
        order_of.append("look")

    desk.tick = tick
    s.office.close = lambda: order_of.append("closed")
    s.start()
    inside.wait(5)
    t = threading.Thread(target=s.stop)
    t.start()
    go_on.set()
    t.join(10)
    assert order_of == ["look", "closed"]


def test_the_emergency_switch_is_a_file(tmp_path):
    w = World(tmp_path / "d")
    desk, job = at(w, "RELEASE")
    killed = serve.stopped_by_file(str(tmp_path))
    f = tmp_path / serve.STOP_FILE
    assert not killed(job)
    f.write_text("")
    assert killed(job)
    other = "aj-" + "1" * 32
    killed.orders = lambda: [job, other]
    f.write_text(sow_number(other) + "\n")
    assert not killed(job)
    f.write_text(f"{sow_number(job)}\n")
    assert killed(job) and not killed(other)
    f.write_text(f"AJ-000000000000\n{sow_number(job)}\n")  # nobody has the first one: then nobody knows what was meant
    assert killed(job) and killed(other)
    f.unlink()
    f.mkdir()  # it is there and cannot be read: then it counts
    assert killed(job)


def test_every_word_health_can_say_has_a_sentence():
    import re

    source = "".join(
        (HERE.parent / "src" / n).read_text()
        for n in ("journal.py", "book.py", "worker.py", "desk.py", "tell_andre.py", "serve.py")
    )
    broken = set(re.findall(r'(?:_break|BrokenLog)\(\s*"([A-Z_]+)"', source))
    assert len(broken) == 7 and broken | {"NOT_CHECKED_YET", "CLOCK_UNSURE", "LOG_WRITE_FAULT"} <= set(
        plain_words.HEALTH
    )
    assert all(plain_words.HEALTH[k].endswith(".") for k in plain_words.HEALTH)
    assert order() and plain_words.health("NEW") == "Something is wrong with the audit desk."
