"""The question-answers check end to end: own pages only, no review text kept, an unread source never counts as fine."""

from __future__ import annotations

import pytest

from checks_support import found, opened, report, run, supplied

KIND = "question-answers"


def sources(*web, faq: tuple = (), reviews: tuple = (), **over) -> dict:
    """``(topic, text)`` claims; each web claim on its own page of the client's site."""
    return {"gbp": {"status": "ok", "fields": []}, "website": {"status": "ok", "pages": [
        {"id": f"web:p{n}", "url": f"https://acme.test/{n}", "updated_days_ago": 5,
         "snippets": [{"id": f"web:p{n}:s", "topic": t, "text": x}]} for n, (t, x) in enumerate(web, 1)]},
        "faq_pack": {"status": "ok", "entries": [
            {"id": f"faq:{n}", "topic": t, "answer": x, "updated_days_ago": 5} for n, (t, x) in enumerate(faq, 1)]},
        "reviews": {"status": "ok", "items": [
            {"id": f"rv{n}", "days_ago": 3, "owner_reply": None,
             "mentions": [{"id": f"rv{n}:m", "topic": t, "text": x}]} for n, (t, x) in enumerate(reviews, 1)]}} | over


def body(src: dict, *topics) -> dict:
    return supplied(timezone="America/Los_Angeles", sources=src,
                    questions=[{"question_id": f"q-{t}", "topic": t} for t in topics])


@pytest.fixture
def o(hd):
    return opened(hd)


def test_each_question_is_answered_or_gets_its_next_step(o):
    got = o.ok(run(o, KIND, body(sources(
        ("parking", "There is parking on site"), ("credit_cards", "Yes"), ("credit_cards", "No"),
        faq=(("credit_cards", "Yes"),), reviews=(("online_booking", "You can book online"),)),
        "parking", "credit_cards", "online_booking", "wait_time")), 201)
    assert found(got) == {"q-credit_cards": "conflicting", "q-online_booking": "unsafe", "q-wait_time": "missing"}
    cards = next(f["detail"] for f in got["result"]["findings"] if f["ref"] == "q-credit_cards")
    assert (cards["answer_to_use"], cards["answer_from"], cards["priority"]) == ("Yes", "faq:1", 1)
    assert cards["stated_in"] == ["faq:1", "web:p2:s", "web:p3:s"] and cards["look_at"] == ["web:p3:s"]
    assert got["result"]["outcome"] == "OK"
    doc = o.ok(report(o, [got["check_id"]]), 201)["content"]
    assert "does not predict" in doc.replace("not know, and does not predict", "does not predict")


def test_an_unread_source_is_never_fine(o):
    src = sources(("parking", "There is parking on site"), reviews=()) | {"reviews": {"status": "unavailable"}}
    got = o.ok(run(o, KIND, body(src, "parking")), 201)
    assert found(got) == {"q-parking": "needs_review"} and got["result"]["outcome"] == "INSUFFICIENT_EVIDENCE"


def test_no_review_text_is_kept(o):
    o.ok(run(o, KIND, body(sources(reviews=(("parking", "Mirabel parked us in the yard"),)), "parking")), 201)
    assert "Mirabel" not in str(list(o.svc.log.iter_records()))


def test_a_page_of_another_site_is_not_an_own_source(o):
    src = sources(("parking", "Yes"))
    src["website"]["pages"][0]["url"] = "https://globex.test/1"
    o.refused(run(o, KIND, body(src, "parking")), 403, "DOMAIN_NOT_AUTHORIZED")


def test_malformed_sources_and_ids_are_refused(o):
    o.refused(run(o, KIND, body({"gbp": {"status": "ok"}}, "parking")), 422, "CHECK_INPUT_INVALID")
    b = body(sources(), "parking")
    b["questions"][0]["question_id"] = "jane@example.com"
    o.refused(run(o, KIND, b), 422, "CHECK_INPUT_INVALID")
    src = sources(("parking", "Yes"))
    src["website"]["pages"] = "none"
    o.refused(run(o, KIND, body(src, "parking")), 422, "CHECK_INPUT_INVALID")
