#!/usr/bin/env python3
"""
Mutation check for the RR-S6 DM responsiveness agent (``src/agents/dm_responsiveness.py``). Each mutant is one
deliberate defect in one rule; the agent's own test file must fail on it.

    cd services/detection-py && python3 devtools/dm_mutants.py            # every mutant
    cd services/detection-py && python3 devtools/dm_mutants.py revoc      # mutants whose label holds "revoc"

Every mutant is applied to a fresh copy of ``src/`` and ``tests/`` in a temporary directory (the checkout is never
edited), laid out like the checkout so the certification tests find ``fixtures/mvp_pools``, then
``tests/test_dm_responsiveness.py`` runs with ``-x``. A mutant whose text is gone is reported ``NOT_APPLIED`` and
fails the run, so the list cannot quietly rot. A kill counts only when pytest exits 1 (tests ran and failed); any
other exit code is ``RUN_ERROR`` and fails the run. A mutant marked equivalent (with the reason) cannot change any
observable behaviour and must survive; if the tests kill it, the reason is wrong and the run fails. Exit 0 only
when every other mutant is killed. Standard library only, plus pytest.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENT = Path("src") / "agents" / "dm_responsiveness.py"
TESTS = "tests/test_dm_responsiveness.py"

# (label, old text, new text[, equivalent-because]): the old text must occur exactly once in the agent
LATER = '    later = any(m.index < ours.index and m.role == "zbm" for m in msgs)\n'
MUTANTS: list[tuple] = [
    # ---- consent gates and planning
    ("other_business gate off", '("consent_other_business", c.business_id != e.business_id),',
     '("consent_other_business", False),'),
    ("unrecorded gate off", '("consent_missing", c.recorded_at is None),', '("consent_missing", False),'),
    ("not-yet-recorded gate off", '("consent_not_yet_recorded", c.recorded_at is not None and c.recorded_at > now),',
     '("consent_not_yet_recorded", False),'),
    ("expiry gate exclusive", '("consent_expired", c.expires_at is not None and c.expires_at <= now),',
     '("consent_expired", c.expires_at is not None and c.expires_at < now),'),
    ("revoked gate off", '("consent_revoked", c.revoked_at is not None and c.revoked_at <= now),',
     '("consent_revoked", False),'),
    ("zone gate off", '("time_zone_unsupported", e.zone not in SUPPORTED_ZONES),', '("time_zone_unsupported", False),'),
    ("no-channel gate off", '("no_consented_channel", not usable),', '("no_consented_channel", False),'),
    ("windows gate off", '("consent_windows_empty", not c.windows),', '("consent_windows_empty", False),'),
    ("limit gate off", '("test_limit_reached", c.left <= 0)) if on]', '("test_limit_reached", False)) if on]'),
    ("channel scope ignored in the plan",
     "    usable = [ch for ch in CHANNELS if ch in c.channels and e.handles[ch] is not None]\n    slots",
     "    usable = [ch for ch in CHANNELS if e.handles[ch] is not None]\n    slots"),
    ("count cap off", "    n = min(e.tests, c.left)", "    n = e.tests"),
    ("15-minute piece accepted", "if length < SEND_TOLERANCE_MINUTES + 1:", "if length < SEND_TOLERANCE_MINUTES:"),
    ("DST check off", "if utc is None or utc_end is None or utc_end - utc != SEND_TOLERANCE:",
     "if utc is None or utc_end is None:",
     "the 15-minute check is a second fence: with US rules a send span whose start and end are each one real "
     "local time never straddles a change (the change hours are skipped or repeated), so the None checks drop it"),
    ("skipped or repeated span end kept", "if utc is None or utc_end is None or utc_end - utc != SEND_TOLERANCE:",
     "if utc is None or (utc_end is not None and utc_end - utc != SEND_TOLERANCE):"),
    ("skipped or repeated slot kept", "                utc = _utc_of_local(local, e.zone)\n",
     "                utc = _utc_of_local(local, e.zone) or local - timedelta(minutes=SUPPORTED_ZONES[e.zone][0])\n"),
    ("slot before now", "if utc < now or not c.recorded_at < utc:", "if not c.recorded_at < utc:"),
    ("slot at recorded_at", "if utc < now or not c.recorded_at < utc:", "if utc < now or c.recorded_at > utc:"),
    ("expiry margin off",
     "                if any(x is not None and not last < x for x in (c.expires_at, c.revoked_at)):",
     "                if False:"),
    ("expiry margin inclusive", "if any(x is not None and not last < x for x in (c.expires_at, c.revoked_at)):",
     "if any(x is not None and not last <= x for x in (c.expires_at, c.revoked_at)):"),
    ("dates reused", "and local.date() not in days", "and True"),
    ("48 h gap back to 24 h", "MIN_SAME_CHANNEL_GAP = 2 * SCORE_WINDOW + SEND_TOLERANCE",
     "MIN_SAME_CHANNEL_GAP = SCORE_WINDOW + SEND_TOLERANCE"),
    ("no alternation", "        want = KINDS[k % 2]", "        want = KINDS[0]"),
    ("sender from the handle", "PlannedTest(ref, ch, SENDERS[ch], e.handles[ch]",
     "PlannedTest(ref, ch, e.handles[ch], e.handles[ch]"),
    ("Phoenix on DST", '"America/Phoenix": (-420, False)', '"America/Phoenix": (-420, True)'),
    # ---- verification
    ("duplicate record allowed",
     "    if len(recs) > 1:\n        return _result(t.ref, t.channel, \"duplicate_record\")",
     "    if False:\n        return _result(t.ref, t.channel, \"duplicate_record\")"),
    ("unreadable thread scored", "    if not readable:\n", "    if False:\n"),
    ("thread order unchecked", "all(a.at <= b.at for a, b in zip(msgs, msgs[1:])) and ", ""),
    ("thread after-export unchecked", " and all(m.at <= end for m in msgs)", ""),
    ("near send not recognised", "                elif t.ref in m.text:", "                elif False:"),
    ("early send allowed", "if ours.at < planned or ours.at > planned + SEND_TOLERANCE:",
     "if ours.at > planned + SEND_TOLERANCE:"),
    ("record channel unchecked", "    if r_channel != t.channel:", "    if False:"),
    ("record text unchecked", "    if r_text != t.text:", "    if False:"),
    ("duplicate send allowed", "    if len(exact) + len(near) > 1:", "    if len(exact) > 1:"),
    ("edit allowed", "    if ours.edited:", "    if False:"),
    ("persona allowed", "    if ours.sender != SENDERS[t.channel]:", "    if False:"),
    ("skew inclusive", "if abs(skew) > MAX_SKEW_SECONDS:", "if abs(skew) >= MAX_SKEW_SECONDS:"),
    ("late send allowed", "if ours.at < planned or ours.at > planned + SEND_TOLERANCE:", "if ours.at < planned:"),
    ("send outside consent allowed", "    if (not _in_window(e, local_sent) or not c.recorded_at < ours.at",
     "    if (False and not _in_window(e, local_sent) or not c.recorded_at < ours.at"),
    # ---- observation and scoring
    ("revocation not ending observation",
     "    stop = min([exported_at] + [x for x in (c.expires_at, c.revoked_at) if x is not None])",
     "    stop = min([exported_at] + [x for x in (c.expires_at,) if x is not None])"),
    ("expiry not ending observation",
     "    stop = min([exported_at] + [x for x in (c.expires_at, c.revoked_at) if x is not None])",
     "    stop = min([exported_at] + [x for x in (c.revoked_at,) if x is not None])"),
    ("next zbm not ending observation",
     '    end = min([stop] + [m.at for m in msgs if m.index > ours.index and m.role == "zbm"][:1])',
     "    end = stop"),
    ("reply at the end instant counted", "if m.index <= ours.index or not m.at < end:",
     "if m.index <= ours.index or m.at > end:"),
    ("unlabeled trusted", '        if m.role == "unlabeled":\n            return',
     "        if False:\n            return"),
    ("unknown sender off for automated", "        if m.sender != handle:",
     "        if m.sender != handle and m.role not in AUTOMATED:"),
    ("automated counted as human", "        if m.role in AUTOMATED:\n            auto = True",
     "        if False:\n            auto = True"),
    ("label conflict off", "        if _skeleton(m.text) in known:", "        if False:"),
    ("skeleton: no NFKC", '    t = unicodedata.normalize("NFKC", text).casefold()', "    t = text.casefold()"),
    ("skeleton: no casefold", '    t = unicodedata.normalize("NFKC", text).casefold()',
     '    t = unicodedata.normalize("NFKC", text)'),
    ("skeleton: punctuation and symbols kept", 'unicodedata.category(ch)[0] in "LN" and',
     'unicodedata.category(ch)[0] in "LNPS" and'),
    ("skeleton: marks kept", 'unicodedata.category(ch)[0] in "LN" and', 'unicodedata.category(ch)[0] in "LNM" and'),
    ("skeleton: whitespace kept", 'if unicodedata.category(ch)[0] in "LN" and not _ignorable(ch))',
     'if (unicodedata.category(ch)[0] in "LN" or ch == " ") and not _ignorable(ch))'),
    ("skeleton: format characters kept", 'unicodedata.category(ch)[0] in "LN" and',
     'unicodedata.category(ch)[0] in "LNC" and'),
    ("skeleton: default-ignorable letters kept", " and not _ignorable(ch))", ")"),
    ("skeleton: Hangul fillers kept", "(0x115F, 0x1160), ", ""),
    ("skeleton: an empty skeleton matches", ' if m.role in AUTOMATED}) - {""}', " if m.role in AUTOMATED})"),
    ("configured texts ignored", "    known = frozenset(e.automated | ", "    known = frozenset(set() | "),
    ("other threads' automated texts ignored", "for _end, msgs in ths.values() for m in msgs\n",
     "for _end, msgs in list(ths.values())[:1] for m in msgs\n"),
    ("empty configured text accepted", "        if not n:\n            raise", "        if False:\n            raise"),
    # AEGIS round 3: a verified test with any zbm message before it on its thread is never scored
    ("later test: rule off", "    if later:\n        # only the first", "    if False:\n        # only the first"),
    ("later test: only when a reply follows (round 2: a later silence scored dm_never)", LATER,
     LATER[:-1] + ' and any(\n        m.index > ours.index and m.role == "business_human" for m in msgs)\n'),
    ("later test: only when no reply follows (a later reply credited)", LATER,
     LATER[:-1] + ' and not any(\n        m.index > ours.index and m.role == "business_human" for m in msgs)\n'),
    ("later test: only an earlier exact planned outbound counts", LATER,
     '    later = any(m.index < ours.index and any(m is x for xs, _n in out_of.values() for x in xs) for m in msgs)\n'),
    # AEGIS round 4: later tests are walked for review; a first silence needs nothing unclear after the next send
    ("later test: not walked (round 3)", "    auto = False\n    human = None\n",
     '    if later:\n        return _result(t.ref, t.channel, "later_test_on_thread")\n'
     '    auto = False\n    human = None\n'),
    ("late check: only plain replies (round 3)", 'm.role != "zbm" and not _clearly_automated(m)',
     'm.role == "business_human" and m.sender == handle and _skeleton(m.text) not in known'),
    ("late check: unlabeled ignored", 'm.role != "zbm" and not _clearly_automated(m)',
     'm.role not in ("zbm", "unlabeled") and not _clearly_automated(m)'),
    ("late check: a stranger's automated message is automated",
     "return m.role in AUTOMATED and m.sender == handle and _skeleton(m.text) in known",
     "return m.role in AUTOMATED and _skeleton(m.text) in known"),
    ("late check: an empty-skeleton automated message is automated",
     "return m.role in AUTOMATED and m.sender == handle and _skeleton(m.text) in known",
     "return m.role in AUTOMATED and m.sender == handle"),
    ("review rows dropped", '                violations.append(Violation(f"message:{ch}:{m.index}", why))',
     "                pass"),
    ("review rows: unlabeled only from the handle", '"unlabeled_message" if m.role == "unlabeled"',
     '"unlabeled_message" if m.role == "unlabeled" and m.sender == e.handles[ch]'),
    ("review rows: label conflict for any role",
     'else "label_conflict" if m.role == "business_human" and _skeleton(m.text) in known else None)',
     'else "label_conflict" if _skeleton(m.text) in known else None)'),
    ("review rows on unreadable threads",
     "        if not readable[ch]:\n            continue\n        for m in msgs:\n            why",
     "        for m in msgs:\n            why"),
    ("attribution: active hour ignored", "        if active:\n            return",
     "        if False:\n            return"),
    ("attribution: active hour exclusive", "m.at >= ours.at - ACTIVE_WINDOW", "m.at > ours.at - ACTIVE_WINDOW"),
    ("attribution: active hour 59 minutes", "ACTIVE_WINDOW = timedelta(minutes=60)",
     "ACTIVE_WINDOW = timedelta(minutes=59)"),
    ("attribution: active hour only for business_human", 'and m.role != "zbm" and m.at >= ours.at',
     'and m.role == "business_human" and m.at >= ours.at'),
    ("attribution: active hour only from the handle", 'and m.role != "zbm" and m.at >= ours.at',
     'and m.role != "zbm" and m.sender == handle and m.at >= ours.at'),
    ("attribution: earlier test keeps no-reply",
     "    if any(m.index > ours.index and end <= m.at < stop and m.role != \"zbm\" and not _clearly_automated(m)\n",
     "    if False and any(m.index > ours.index and m.role != \"zbm\" and not _clearly_automated(m)\n"),
    ("attribution: reply at the next instant ignored", "and end <= m.at < stop and", "and end < m.at < stop and"),
    ("attribution: reply after consent ends counted", "and end <= m.at < stop and", "and end <= m.at and"),
    ("24 h line exclusive", "    within = seconds <= SCORE_WINDOW_SECONDS",
     "    within = seconds < SCORE_WINDOW_SECONDS"),
    ("exactly-24 h observation scored", "    if end - ours.at <= SCORE_WINDOW:",
     "    if end - ours.at < SCORE_WINDOW:"),
    ("short observation scored", "    if end - ours.at <= SCORE_WINDOW:", "    if False:"),
    ("timed on the app clock", "        seconds = int((human.at - ours.at).total_seconds())",
     "        seconds = int((human.at - r_sent_at).total_seconds())"),
    # ---- evidence
    ("unconsented evidence dropped",
     '        violations += [Violation(f"record:{ref}", "unconsented_record") for ref, *_ in recs]', "        pass"),
    ("unplanned record dropped",
     '    violations += [Violation(f"record:{ref}", "unplanned_record") for ref, *_ in recs if ref not in planned]',
     "    pass"),
    ("unplanned message dropped",
     '                violations.append(Violation(f"message:{ch}:{m.index}", "unplanned_message"))',
     "                pass"),
]


def run(only: str | None = None) -> int:
    rows, bad = [], 0
    with tempfile.TemporaryDirectory(prefix="dm-mutants-") as tmp:
        for label, old, new, *why in MUTANTS:
            equivalent = why[0] if why else None
            if only and only not in label:
                continue
            repo = Path(tmp) / f"m{len(rows)}"
            work = repo / "services" / "detection-py"
            shutil.copytree(ROOT / "src", work / "src", ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(ROOT / "tests", work / "tests", ignore=shutil.ignore_patterns("__pycache__"))
            (repo / "fixtures").symlink_to(ROOT.parents[1] / "fixtures", target_is_directory=True)
            target = work / AGENT
            text = target.read_text(encoding="utf-8")
            if text.count(old) != 1:
                rows.append((label, f"NOT_APPLIED (found {text.count(old)} times)"))
                bad += 1
                continue
            target.write_text(text.replace(old, new, 1), encoding="utf-8")
            proc = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", TESTS],
                                  cwd=work, capture_output=True, text=True,
                                  env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"})
            # pytest exits 1 only when tests ran and failed; any other code means the mutant broke the run itself
            if proc.returncode == 1 and equivalent:
                state, bad = "KILLED BUT MARKED EQUIVALENT", bad + 1
            elif proc.returncode == 1:
                state = "killed"
            elif proc.returncode == 0 and equivalent:
                state = f"survived (equivalent: {equivalent})"
            elif proc.returncode == 0:
                state, bad = "SURVIVED", bad + 1
            else:
                state, bad = f"RUN_ERROR (pytest exit {proc.returncode})", bad + 1
            rows.append((label, state))
    width = max((len(r[0]) for r in rows), default=10)
    for label, state in rows:
        print(f"{label:{width}}  {state}")
    killed = sum(1 for r in rows if r[1] == "killed")
    print(f"\n{killed} killed / {len(rows)} mutants; {bad} problem(s)")
    return 1 if bad or not rows else 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1] if len(sys.argv) > 1 else None))
