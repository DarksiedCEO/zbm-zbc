#!/usr/bin/env python3
"""PRACTICE. Judges what Railway's log and Railway's words say, with the functions of the sitting's own runner (sitting_runner.py). No rule of its own.

  row     --service S --deployment ID --made TIME --logs DIR [--read TIME] < text    keeps the lines of one deployment as the sitting's evidence file holds them
  closed  --service S --logs DIR          one activated owner: shut and never used?
  open    --logs DIR                      coordinator and five owners: is the business open?
  again   --service S --before DIR --logs DIR    after a new deployment of S: a new boot, one OPENED more than in the older logs, and all open
  watch   --logs DIR --due SECONDS        the observer: armed for this due, and no trouble stands? (part 1: no mail is asked)
  all     --logs DIR --due SECONDS --receipt ID    the whole close of control-activation, with the test mail (part 2)
  word    --service S --status WORD       would the runner take this word of Railway for a running service?
Exit 0: yes. Exit 1: the runner refuses, and the line says with which word. --repo REPO always."""
import argparse
import datetime
import json
import re
import sys
from pathlib import Path


def rows(logs, services):
    out = {}
    for n in services:
        f = Path(logs) / (n + ".json")
        if not f.is_file():
            raise SystemExit("STOP: no log of %s was kept in %s: give `row` first" % (n, logs))
        out[n] = json.loads(f.read_text())
    return out


def lines_of(text):
    """Text as it is copied, or the JSON that the connector or the command line gives: one message with its time in each row."""
    try:
        found = json.loads(text)
        found = found.get("logs", found.get("lines")) if isinstance(found, dict) else found
        said = [x if isinstance(x, str) else ("%s %s" % (x.get("timestamp", ""), x.get("message", ""))).strip() for x in found]
    except (ValueError, AttributeError, TypeError):
        said = text.splitlines()
    return [x for x in said if x.strip()]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=("row", "closed", "open", "again", "watch", "all", "word"))
    for x in ("repo", "logs", "service", "deployment", "made", "read", "due", "receipt", "status", "before"):
        p.add_argument("--" + x)
    a = p.parse_args(argv)
    needed = {"row": ("logs", "service", "deployment", "made"), "closed": ("repo", "logs", "service"), "open": ("repo", "logs"), "again": ("repo", "logs", "service", "before"), "watch": ("repo", "logs", "due"),
              "all": ("repo", "logs", "due", "receipt"), "word": ("repo", "service", "status")}[a.what]
    if missing := [x for x in needed if getattr(a, x) is None]:
        p.error("also needed: " + ", ".join("--" + x for x in missing))
    if a.what == "row":
        every = lines_of(sys.stdin.read())
        said = [x for x in every if "ZBM_BACKUP " in x]
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        Path(a.logs).mkdir(parents=True, exist_ok=True)
        (Path(a.logs) / (a.service + ".json")).write_text(json.dumps({"deployment_id": a.deployment, "deployment_created_at": a.made, "captured_at": a.read or now, "lines": said}, indent=1))
        print("%s: %d lines kept of %d. The last line of all: %s" % (a.service, len(said), len(every), re.sub(r"[^ -~]", "?", every[-1])[:200] if every else "none"))
        return 0
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(a.repo).resolve() / "deploy/gate5"))
    import sitting_runner as sr
    six = ("coordinator", *sr.OWNER_ORDER)
    try:
        if a.what == "closed":
            good = "shut and never used, boot %s" % sr.owner_is_closed(rows(a.logs, (a.service,)), a.service)
        elif a.what == "open":
            logs = rows(a.logs, six)
            sr.business_is_open(sr.supervisor_lines(logs, six))
            good = "coordinator and all five are open" + sr.order_not_proven(logs)
        elif a.what == "again":
            logs, old = rows(a.logs, six), rows(a.before, six)
            now, was = sr.supervisor_lines(logs, six), sr.supervisor_lines(old, six)
            times = [sum(x["reason"] == "OPENED" for x in y["coordinator"]) for y in (was, now)]
            why = ["the same log of %s as before" % n for n in six if logs[n]["captured_at"] <= old[n]["captured_at"]]
            why += ["%s has not started anew" % a.service] if now[a.service][-1].get("boot") == was[a.service][-1].get("boot") or logs[a.service]["deployment_id"] == old[a.service]["deployment_id"] else []
            why += ["the coordinator service has not said OPENED once more (%d, %d)" % tuple(times)] if times[1] <= times[0] else []
            if why:
                print("NO: " + "; ".join(why))
                return 1
            sr.business_is_open(now)
            good = "%s started anew and all are open again" % a.service
        elif a.what == "watch":
            said = sr.supervisor_lines(rows(a.logs, ("observer",)), ("observer",))["observer"]
            sr.observer_is_armed(said, int(a.due))
            good = "armed for %s, no trouble stands%s. Whether its mails arrive was not asked" % (a.due, sr.also_told(sr.observer_troubles(said)))
        elif a.what == "all":
            logs = rows(a.logs, (*six, "observer"))
            _, told = sr.all_are_open(logs, int(a.due), a.receipt)
            good = "control-activation would close" + sr.also_told(told) + sr.order_not_proven(logs)
        else:
            sr.status_runs(a.service, a.status)
            good = "the runner takes %s for a running service" % a.status
    except sr.Refused as e:
        print("NO: %s %s" % (e, json.dumps(list(e.more), default=str)[:1500]))
        return 1
    print("YES: " + good)
    return 0


if __name__ == "__main__":
    sys.exit(main())
