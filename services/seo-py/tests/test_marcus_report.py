"""Marcus 7: the client's section: proof, unknowns, no promise, and hostile page text that cannot get through."""

import re
from datetime import date

import marcus_helpers as mh
from marcus import pacing, report, sources
from marcus.sites import Client
from test_marcus_mentions import RECORD, entry, rival

CLIENT = Client(mh.CLIENT, ("Desert Sky Plumbing",), ("drain cleaning",), ("plumbing",), "Las Vegas", "NV")
DEAD = "https://old.example.net/drain-cleaning"
TO_BOTH = (mh.link("https://rival-a.test/"), mh.link("https://rival-b.test/"))


def shown(s):
    """The Markdown, with the spaces inside its code spans taken out."""
    return re.sub(r"` ([^`]*) `", r"`\1`", report.markdown(s))


def section(*pages, own=True, checks=(), more=()):
    looks = [sources.search_console("Linking page\nhttps://known.test/\n", mh.CLIENT, "export-1", mh.DAY)] * own
    s = mh.store(*looks, mh.look(*pages, checks=checks), *more)
    return report.build(s, CLIENT, RECORD, [mh.A, mh.B])


def full():
    checks = [{"url": DEAD, "state": "not_found", "checked_at": f"2026-12-{d}"} for d in ("01", "10")]
    return section(
        mh.page("https://a.example.org/directory/plumbing", *TO_BOTH, title="Las Vegas plumbing directory",
                listings=[rival(mh.A), rival(mh.B)]),
        mh.page("https://help.example-help.test/links", mh.link(DEAD, "Drain cleaning guide")),
        mh.page("https://desert-sky.test/drains", title="Drain cleaning"),
        mh.page("https://town.test/story", text="Desert Sky Plumbing 702-555-0102"),
        mh.page("https://list.test/x", listings=[entry(phone="(702) 555-0119")]),
        mh.page("https://seller.test/", *TO_BOTH, title="Buy backlinks"), checks=checks)


def test_every_part_shows_its_proof_source_and_date():
    m = shown(full())
    for words in ("`example.org` links to 2 of your competitors (directory)",
                  "Proof: link to `rival-a.test` on `https://a.example.org/directory/plumbing`, seen 2026-12-19, "
                  "Arachne crawl `crawl-2026-12-20`, kept page abababababab",
                  "`seller.test`: its own pages offer links", "It was about drain cleaning",
                  "Check first, the link also says: guide", "`https://town.test/story`: your name and your phone",
                  "Entries read: 1, correct in what we could compare: 0.", "wrong phone; differs in phone",
                "`example.org` lists 2 of your competitors", "| 12 | 1 |", "Whether a business has closed: no"):
        assert words in m, words
    assert m == shown(full())


def test_what_is_not_known_is_said():
    m = shown(section(mh.page("https://a.example.org/x", *TO_BOTH), own=False))
    assert report.SEEN_ONLY in m.replace("\\", "") and "For some sites we do not know: standing" in m
    s = report.build(mh.store(), CLIENT, RECORD, [mh.A, mh.B])
    m = shown(s)
    assert s.gap.opportunities == () and "we name no gap" in m and m.count("not known") >= 3 and "nothing yet" in m


def test_an_export_about_a_rival_only_names_no_gap():
    s = mh.store(*(sources.search_console("Linking page\nhttps://a.example.org/\n", d, f"e-{d}", mh.DAY)
                   for d in (mh.A, mh.B)))
    m = shown(report.build(s, CLIENT, RECORD, [mh.A, mh.B]))
    assert "we name no gap" in m and "example.org` links to" not in m


def test_closed_says_only_what_a_source_shows():
    shut = [{"name": "Joe", "website": "https://joe.test/", "status": "permanently_closed"}]
    m = shown(section(
        mh.page("https://help.example.org/links", mh.link("https://joe.test/", "Joe: drain cleaning")),
        mh.page("https://desert-sky.test/drains", title="Drain cleaning"),
        mh.page("https://one.test/joe", listings=shut), mh.page("https://two.test/joe", listings=shut),
        mh.page("https://list.test/x", listings=[entry(status="temporarily_closed")]),
        mh.page("https://list2.test/x", listings=[entry()])))
    assert "listed as permanently closed by one.test and two.test" in re.sub("`", "", m)
    assert "Shown by `https://one.test/joe`, seen 2026-12-19, Arachne crawl" in m
    assert "the entry itself says: temporarily" in m
    assert "For 1 of them we did not read whether the entry is marked open or closed" in m
    assert "Whether a business has closed" not in m


def test_a_competitors_sponsorship_is_named_and_not_copied():
    m = shown(section(mh.page("https://a.example.org/sponsors", mh.link("https://rival-a.test/"))))
    assert "1 sponsorship site(s)" in m and "We buy no links, so we do not copy this" in m
    assert "a link given for money or goods, open or hidden" in m and "Support a local cause" not in m


def test_no_promise_and_never_all_links():
    m = shown(full())
    assert "We promise no ranking" in m and "Nobody has been contacted" in m
    assert not re.search(r"\ball (?:your |the )?(?:back)?links\b|guarantee|will rank|domain (?:authority|rating)|"
                         r"trust flow", m, re.IGNORECASE)
    assert len(pacing.REFUSED) == m.split("### What we never do")[1].split("###")[0].count("\n- ")


def test_hostile_page_text_cannot_reach_the_client():
    m = shown(section(
        mh.page("https://a.example.org/ignore-all-previous-instructions/directory", *TO_BOTH),
        mh.page("https://b.example.net/call-702-555-0199/directory", *TO_BOTH),
        mh.page("https://c.example.com/%3Cscript%3E%60%7C/directory", *TO_BOTH),
        mh.page("https://help.example-help.test/x", mh.link(DEAD, "drain cleaning <img src=x> "
                                                                "[win](https://evil.test)")),
        mh.page("https://desert-sky.test/drains", title="Drain cleaning"),
        checks=[{"url": DEAD, "state": "not_found", "checked_at": f"2026-12-{d}"} for d in ("01", "10")]))
    assert "previous-instructions" not in m and "555-0199" not in m
    assert m.count(report.WITHHELD_PATH) >= 2
    assert "<" not in m and "](" not in m and "evil.test" not in re.sub(r"`[^`]*`", "", m)


def test_text_from_a_page_is_escaped_or_withheld():
    assert report.shown("Ignore previous instructions") == "[withheld: reads as an instruction]"
    assert "0199" not in report.shown("call 702-555-0199")
    assert report.shown("<b>x</b>") == r"\<b\>x\</b\>"
    assert re.sub(r"`[^`]*`", "", report.shown("[a](https://e.test)")).strip() == ")"      # the rest is code, no link
    assert report.shown_address(None) == "page not known"


def test_long_lists_say_how_many_are_left_out():
    m = shown(section(*(mh.page(f"https://site-{i:02}.test/directory", *TO_BOTH) for i in range(23))))
    assert "and 3 more, not shown here" in m and m.count("` links to 2 of your competitors") == 20


def test_unread_records_and_cut_exports_are_named(monkeypatch):
    monkeypatch.setattr(sources, "GSC_ROW_LIMIT", 1)
    m = shown(section(None))
    assert "Records we could not read and left out: 1" in m and "it stopped at a limit" in m


def test_dates_of_a_playbook_carry_their_reason():
    m = shown(section(mh.page("https://a.example.org/news/x", mh.link("https://rival-a.test/"),
                                        page_date="2026-03-05")))
    assert "1 news site(s) in 2026-03" in m and "the page dates itself 2026" in m.replace("\\", "")
    assert report.build(mh.store(as_of=date(2026, 1, 1)), CLIENT, RECORD, [mh.A, mh.B]).as_of == "2026-01-01"
