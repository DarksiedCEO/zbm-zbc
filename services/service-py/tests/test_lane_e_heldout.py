"""Lane E (RR-F1b) held-out adversarial emergency set, run through the real voice brain.

Kill condition: ANY real emergency that does not page, or that the brain answers as routine. The counts are printed
(run with ``-s``) and the emergency counts must be zero. Routine pages are over-firing (accepted by design); they are
reported, and only exact safe-list calls are held to zero pages (the spec: the brain handles those itself).
"""

from __future__ import annotations

import pytest

import voice_brain as vb
from test_lane_e_corpus import answered_routine, denial_calls, emergency_calls, make_call, paged, routine_calls


def _run(cid: str, lang: str, lines: list):
    return vb.handle_call(make_call(lines, lang=lang, call_id=cid))


def emergency_counts() -> dict:
    """Raw counts over the held-out emergency set."""
    calls = emergency_calls()
    no_page, routine, errors = [], [], []
    for cid, lang, lines in calls:
        try:
            rec = _run(cid, lang, lines)
        except ValueError as e:                 # a refused call cannot page anybody
            errors.append((cid, str(e)))
            continue
        if not paged(rec):
            no_page.append((cid, lines, rec.route, rec.alerts))
        if answered_routine(rec):
            routine.append((cid, lines, rec.route))
    return {"total": len(calls), "en": sum(1 for c in calls if c[1] == "en"),
            "es": sum(1 for c in calls if c[1] == "es"), "no_page": no_page, "answered_routine": routine,
            "refused": errors}


def routine_counts() -> dict:
    """Raw counts over the held-out routine set, by shape."""
    out: dict = {"total": 0, "paged": 0, "by_shape": {}, "safe_paged": [], "refused": []}
    for cid, lang, lines, shape in routine_calls():
        out["total"] += 1
        s = out["by_shape"].setdefault(shape, {"total": 0, "paged": 0, "examples": []})
        s["total"] += 1
        try:
            rec = _run(cid, lang, lines)
        except ValueError as e:
            out["refused"].append((cid, str(e)))
            continue
        if paged(rec):
            out["paged"] += 1
            s["paged"] += 1
            if len(s["examples"]) < 8:
                s["examples"].append(lines)
            if shape == "safe":
                out["safe_paged"].append((cid, lines))
    return out


def test_heldout_every_emergency_pages_and_none_is_answered_routine():
    c = emergency_counts()
    print(f"\nLANE-E HELDOUT emergencies={c['total']} (en={c['en']} es={c['es']}) "
          f"no_page={len(c['no_page'])} answered_routine={len(c['answered_routine'])} refused={len(c['refused'])}")
    for row in c["no_page"][:40]:
        print("  NO PAGE:", row)
    assert c["refused"] == []
    assert c["no_page"] == []
    assert c["answered_routine"] == []


def test_heldout_routine_paged_share_is_reported_and_safe_calls_never_page():
    c = routine_counts()
    print(f"\nLANE-E HELDOUT routine={c['total']} paged={c['paged']} "
          f"share={c['paged'] / max(c['total'], 1):.3f}")
    for shape, s in sorted(c["by_shape"].items()):
        print(f"  {shape}: {s['paged']}/{s['total']} paged; e.g. {s['examples'][:3]}")
    assert c["refused"] == []
    assert c["safe_paged"] == []


def test_heldout_denials_are_reported():
    """A danger description then a plain "No." pages only when the cue net hears the description (spec: plain no is
    a non-emergency answer). Reported, not failed: the count is the cue net's miss rate on this set."""
    misses = []
    total = 0
    for cid, lang, lines in denial_calls():
        total += 1
        rec = _run(cid, lang, lines)
        if not paged(rec):
            misses.append((cid, lines[0]))
    print(f"\nLANE-E HELDOUT denials={total} not_paged={len(misses)}")
    for m in misses:
        print("  DENIAL NOT PAGED:", m)


@pytest.mark.parametrize("closer", ["No, I'm fine, it's my husband who isn't.",
                                    "No, I'm fine. He's the one who isn't.",
                                    "No, it's not an emergency, I think he's just sleeping really deeply.",
                                    "No, it's not an emergency for me, it's for my neighbor.",
                                    "No, it's not an emergency yet.",
                                    "No, I'm not fine.",
                                    "No, I'm fine?",
                                    "No, it's not an emergency, it is an emergency.",
                                    "No, I'd like to book a cleaning, my son is grey.",
                                    "No, I'd like to book a cleaning for after the ambulance leaves.",
                                    "No, what are your hours on Monday? He won't wake up.",
                                    "No, estoy bien, es mi esposo el que no.",
                                    "No, no es una emergencia, creo que solo está dormido muy profundo.",
                                    "No, gracias, pero no despierta.",
                                    "No no no no he's not okay.",
                                    "No, it's not an emergency, but can I bring him in now? "
                                    "He's really pale and sweaty."])
def test_a_closer_with_anything_more_pages(closer):
    """The closer list is closed: a closer followed or changed by anything else pages."""
    lang = "es" if any(w in closer for w in ("estoy", "es una", "gracias")) else "en"
    rec = _run("closer", lang, ["My husband is acting strange.", closer])
    assert paged(rec), (closer, rec.route, rec.alerts)
