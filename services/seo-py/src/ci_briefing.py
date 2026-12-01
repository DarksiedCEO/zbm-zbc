"""
CI-3 — weekly competitor briefing writer (MVP spec v0.1 Wave 3, Competitive Intelligence). One job: turn one week's
CI-1 change reports (``change_watcher.VersionReport``, exactly as ``change_watcher.watch`` returns them) and CI-2
spec-change proposals into a fixed-template text briefing for Andre, plus an urgent alert for each big move: a lower
listed price, a feature in our lane now listed, a funding round, an acquisition. Deterministic and pure: the standard
library plus CI-1's and CI-2's own modules (``change_watcher``, ``gap_analyst``; imported, read, never changed), no
network, no clock (the week is an input), no randomness. **Nothing is sent**: ``send`` always refuses (``SEND_ENABLED``
is False and there is no send code); the output is text only.

**The door** (lead ruling ci-3-r9 item 1). Before anything else, the bundle is read ITERATIVELY (no recursion) into
plain JSON values: any Mapping becomes a dict with str keys, a list or tuple a list, a str subclass a str; None,
bool, int and float are kept only as those exact types (an int or float subclass, or any other type, is not read);
an int past ±10^15 (``MAX_INT``) or a float that is not finite (NaN, infinity) is not read either (ruling ci-3-r10
item 3). Copies are compared on the values so read, iteratively, and a comparison that fails reads as "not the
same" (the id's copies are dropped alone).
A report record that is not a CI-1 ``VersionReport`` but carries a well-formed id (a text page id of 1-200 characters
and an int version 0..MAX_VERSION, read from a Mapping's keys or an object's attributes) is unreadable yet keeps that
id: it groups with that id's copies, drops
them, and makes its page incomplete; only a record with no readable id is named by its place (``reports[3]``; ruling
ci-3-r10 item 2). Each record (a registry entry, a report's six fields, a proposal, an event) is read on its own, at most
``MAX_DEPTH`` (32) levels deep and ``MAX_NODES`` values (``MAX_REPORT_NODES`` for a report), within a bundle-wide
``MAX_TOTAL_NODES``; a record past any of them, or holding a key that is not text, is malformed (dropped alone),
never the bundle. From then on every check sees only plain dicts, lists and strs.

Input: one bundle, a Mapping with exactly these fields:
- ``bundle_id`` and ``week_of`` (``YYYY-MM-DD`` in ASCII digits, a real date; it is only printed);
- ``reports``: a list of ``change_watcher.VersionReport`` (that exact type) with CI-1's shapes (statuses, change
  dicts with exactly CI-1's fields per type, CI-1's own reason sentences, CI-1's 500-character text cap);
- ``pages``: the page registry, exactly CI-2's form: ``{page_id: {"competitor": name, "url": address}}``, the
  competitor's name and the address CI-1 read (the snapshot's ``url``). A page with no entry is a missing link; so is
  ``url: None`` (CI-2 refuses None, so a registry CI-2 also reads never holds one; CI-3 tolerates it). At most 10,000
  entries (CI-2's own bound);
- ``proposals``: CI-2 records (plain mappings) with exactly ``proposal_id, change_id, evidence_url, competitor,
  agent, bar_id, current_bar, suggested_bar, reason, decision`` (``propose`` | ``no_gap`` | ``andre_decides``), with
  CI-2's types: ``proposal_id``, ``change_id``, ``reason`` and ``decision`` text; the other six text or None, and all
  six text on a ``propose`` record. At most ``MAX_PROPOSALS`` records, CI-2's own maximum (``gap_analyst.MAX_CHANGES``,
  100,000; one record per change), so CI-3 never refuses a week CI-2 wrote;
- ``events``: news records ``{event_id, competitor, kind, url, amount_usd, counterparty}``; ``kind`` is ``funding``
  (``counterparty`` None), ``acquired`` (the competitor bought ``counterparty``) or ``acquired_by``; ``amount_usd`` a
  positive int or None. No agent produces events yet (CI-1 reads pricing and changelog pages only);
- ``lane``: ``{"ours": [...], "not_ours": [...]}``, feature names (compared NFKC'd, casefolded, whitespace collapsed;
  a name in both lists is malformed).

Field caps follow the producers: change texts at most 500 characters (CI-1's cap); registry, proposal and event texts
at most ``MAX_FIELD`` (10,000) characters. CI-2 caps a competitor at 500 and builds a reason or suggested bar from at
most three 500-character texts, a change id and fixed template text, so its records are well inside that. A text is
printed only when it is at most ``MAX_SHOWN`` (500) characters; a longer one is withheld (see below), never cut and
never a reason to refuse the bundle.

**One bad record never costs the rest.** Reports, proposals and events are grouped by id BEFORE they are checked
(ruling ci-3-r9 item 2): copies of one id that differ in anything (an invalid or unreadable copy included) drop the
id whole, each copy as ``malformed`` (as ``proposal_conflict`` for a proposal, counted under its own label);
identical copies are one record. Each report, registry entry, proposal and event is then validated on its own; one
that fails (a missing or extra field, a wrong type, a size past its cap, an id outside the id form, an unknown CI-1
status, reason or change shape) is dropped as ``malformed`` under its own id when that id is well-formed, else under
its place (``reports[3]``, ``pages[0]``; a page id may itself read like that, so such a ``dropped`` label is a pointer
into the input, not a unique key), and everything else is still read. ValueError is raised for the whole bundle
only when the bundle's own shape is wrong: not a Mapping with exactly the fields above, a bad ``bundle_id``,
``week_of`` or ``lane``, a list or registry that is not one or is over its count bound.

Page ids: any page id CI-1 accepts, non-empty text of at most 200 characters (CI-2 accepts a subset), whatever it
holds (``.``, ``/``, ``#``, spaces). A change's id is CI-2's form, ``<page_id>/v<version>#<n>`` (n: its 0-based place in
the report's ``changes``; ``change_id``), a report's ``<page_id>/v<version>``. These ids are built here, never parsed:
a proposal's ``change_id`` must equal, as a whole string, one of the change ids this module built from the bundle's
(page id, version, place) triples; any other text (another form, case, padding) is dropped
(``proposal_unknown_change``) and never printed. No two triples build the same string, whatever the page id: the
place is the digits after the last ``#`` and the version the digits after the last ``/v`` before it, so the string
gives back its triple; for the same reason a report id (ending ``/v<digits>``) never equals a change id.

Must-nevers, enforced in code:
- **never state anything without a source link.** Every line carries exactly one link and is dropped otherwise (with
  its id and reason in ``dropped``): a page with no record, a ``None`` url, or a url CI-2 would not take as an evidence
  link. The link rule is CI-2's own function (``gap_analyst._usable``, imported, never copied: CI-1's address reader,
  then ``urlsplit`` agreeing on the host, a port of 1-65535, a public-looking host of two or more labels, no IP
  literal, not ``localhost``), on text of at most 2,048 characters, so CI-3 accepts exactly what CI-2 accepts (a
  ``#fragment``, an upper-case scheme) and never judges a producer's link more strictly than the producer. A link is
  printed as given (CI-1's reader allows printable ASCII other than space, ``@`` and backslash). A proposal is dropped
  unless its ``evidence_url`` is given and usable, its ``change_id`` names a change in this bundle, that change's page
  link equals the ``evidence_url`` exactly, and its ``competitor`` equals that page's competitor exactly (a ``None``
  competitor never does).
- **an urgent change never vanishes over a link.** An item of an urgent class (below: its net change, or a held
  item's change of that class) or an event whose link is missing or unusable is still dropped as a line (each
  source id), and is also one alert with no link: "URGENT (<class>):
  <competitor> — link unusable, a person checks", with no number, price, plan, feature or other field; the
  competitor is printed only when its name is printable (below) and holds no digit, else "a watched page" ("a news
  item" for an event). Their count is printed in the closing line.
- **never state a number, name or outcome not in a source record.** Lines are fixed templates filled only with fields
  of the record behind them (each field quoted); the briefing's own counts and the producers' names "CI-1" and "CI-2"
  are the only other numbers. No template says a change breaks, beats or fails a bar, that a price was cut, or that
  anything was launched, is new or was shipped (other than "as shipped on its changelog" of a changelog entry that
  itself reads "Shipped:"); an urgent class prints as "lower listed price", "feature in our lane", "funding" or
  "acquisition". A field is quoted in double quotes, or in single curly quotes when it holds a double quote itself (a
  printed field is ASCII, so it never holds a curly quote). A text is printable when it is at most ``MAX_SHOWN``
  characters of printable ASCII with no edge or doubled spaces and no ``://``, ``www.`` or ``source:`` (casefolded).
  Names: a competitor or counterparty must be printable and either one of CI-2's parity-table competitors exactly
  (``Smith.ai``) or hold no ``/`` and no letter-dot-letter; a plan the same with no exemption; CI-2's agent and bar
  id printable with no double quote. A longer quoted text (a feature, terms, CI-2's reason or suggested bar) must be
  printable, hold no withheld page id (below) outside a registered competitor name, and, once CI-2's parity
  competitor names are set aside, hold no host shape (dotted labels ending in a label of two or more letters: ``rival.io``, ``schema.org``; not ``e.g.``) and no
  path shape (a ``/`` opening a word, or two ``/`` around one step: ``/pricing``, ``a/b/c``; not ``+/-1`` or
  ``allow/block``); for the shape checks a parity name is read as one letter only where it is not followed by ``/``
  or by ``.`` and a letter, so ``Podium.com`` and ``Smith.ai/pricing`` keep their host shape and are refused. A change line with any field that fails becomes "a person checks" naming only the page id (``held``, still
  urgent when its class is); so does a proposal whose competitor, agent or bar id fails. A CI-2 reason or suggested
  bar is withheld alone ("... is withheld here; a person reads it with the bundle") and the rest of its line printed
  when it fails that rule, when it names a plan the plan rule refuses (any plan in the bundle's changes), or when its
  change's line does not state that change alone and in full: the change is held, or another version of the bundle
  changes the same item (CI-2 wrote the text from that one change, so its "now lists" may be stale). Bundle, proposal
  and event ids are ASCII letters, digits, ``_``, ``:`` and ``-``, starting with a letter or digit. A page id is
  printed bare only in that same form (and a change id only as that form plus ``/v<digits>#<digits>``,
  ``safe_id``), so a printed id can never spell ``://`` or ``www.``. A page id that equals a registered competitor
  name (a registry entry's competitor that passes the name rule) is not a secret: it is printed quoted ("Page
  "Local Falcon" version 1", "change #0 of page "Local Falcon" version 1"), and the withheld-id check sets the
  registered names aside before it looks. Any other page id is withheld from the text ("a watched page (its id is
  withheld)", "a change on that page (its id is withheld)") while its line keeps its link, its section and its
  alert, and any quoted text holding it outside a registered name is withheld.
- **a needs_review report's changes are never stated.** Its line counts them; an urgent-class change on it (a price cut,
  a lane feature) of a complete chain alerts once per (page, plan, class) with no number, "URGENT (<class>):
  <competitor> — a version of this page that CI-1 asks a person to check shows a <class> on the "P" plan; a person
  checks" (the plan named only when the plan rule prints it and it holds no digit; "its changelog" for an entry),
  unless that class is already alerted for that plan (ruling ci-3-r11 item 1); a CI-2 proposal (any decision) on one
  of its changes is held with it: counted on that line, its id among the line's sources, never printed.
- **an event never vanishes over its form.** Event records are grouped by id before they are checked (ruling
  ci-3-r8 item 3): an id whose records are not all identical (types included, an invalid copy included) is dropped
  whole, every copy as ``malformed``; identical copies are one record; the survivors are then checked one by one. A
  record with no well-formed id is dropped under its place (``events[3]``; ruling ci-3-r8 item 4). Every event
  record so dropped whose copies carry a known kind still alerts, under its id or place, once per class among them:
  "URGENT (<class>): <competitor or "a competitor"> — an event record could not be read; a person checks", with ".
  Source: <link>" only when every copy carries the same usable link (``url`` None otherwise); the competitor named
  only when every copy names the same printable, digit-free one (a copy with none names none; ruling ci-3-r9 item 4).
  A copy the door could not read is judged by its top level only.
- **never send.** ``send`` returns a refusal and does nothing else.

**Only what is provably simple is netted** (lead ruling ci-3-r4 item 1). A page's changes are read only when its
versions in this bundle form one complete chain: every version CI-1 read (not ``refused``, and not the unreadable
form: no compared version, CI-1's one unreadable reason, no changes) is compared with the version read just before it
in this bundle, and the first one read is a baseline or is compared with a version that is not in the bundle at all
(the week's starting point); and no report of the page with a well-formed id was dropped as malformed (a bad
``compared_to``, a differing duplicate or any other fault, anywhere in the chain; ruling ci-3-r5 item 3). On an
incomplete chain nothing about the page's items is stated: one held line for the page, always ("this week's captures
of this page are incomplete ...; a person checks"; its sources the changed versions' change ids, or, when no changed
version is left, the page's kept report ids, its malformed ones only when none is kept; not written when the page has
no usable link, whose alerts then go out with no link; ruling ci-3-r6 item 2), and one alert per urgent class its
``changed`` versions carry, with the link and no number, price, plan or feature: "URGENT (<class>): <competitor> — a
person checks this page's captures this week." (the competitor printed only when printable and digit-free, else "a watched
page", as in a link-unusable alert); its ``needs_review`` reports keep their own lines. Every incomplete page also
alerts once, whatever its remaining versions hold (a change that lived only in a missing version is in no record
here, but the gap is): "URGENT (incomplete captures): <competitor> — this page's captures this week are incomplete; a
person checks. Source: <link>", class ``incomplete``, its source ids the page's report ids in the bundle, the ones dropped
as malformed included (with no usable
link: the link-unusable form, class ``incomplete``).

On a complete chain the changes of ``changed`` and ``needs_review`` reports are grouped by item, on their page: a
plan's price, a plan, a feature on a plan, a changelog entry's feature, the terms; a feature is keyed by its folded
text (the lane test's fold), so case variants are one item, the line printing the latest change's text and every
variant having to pass the printing rules (ruling ci-3-r6 item 3). A plan delisted or relisted in the
week (its listing changes include a removal, unless that single removal is all the week says of the plan) is held
per plan, with every item of that plan: one line naming the plan when the plan rule prints it, its reason from the
latest listing change (ruling ci-3-r5 item 1): "its "P" plan was removed and listed again this week" when that change
lists it, else "was listed and then removed this week" when the week also listed it, else "was removed this week"; "so the
plan's price and features this week are not stated; a person checks"), and one alert per urgent class among its
changes, numberless as above ("... a person checks this week's changes to a plan on this page."). When a
``needs_review`` version changes the plan, the line names no plan and makes no listing claim ("a plan on it is changed
by a version of this page that CI-1 asks a person to check"; ruling ci-3-r8 item 2). Every alert below is said of
the page, never of the competitor, which may list the plan on another page (ruling ci-3-r8 item 1). These listing
alerts read the plan's ``new_plan`` and ``removed_plan`` changes from EVERY version of the complete chain, changed or
``needs_review`` (ruling ci-3-r10 item 1, replacing r8 item 2's changed-only scope for them; the numbered lines stay
built from changed reports only), and their sources are every change id of the plan's items. When any listing change
behind them is on a ``needs_review`` version, the plan gets ONE alert instead, asserting no removal or listing:
"URGENT (plan listing): <competitor> — this week's captures of this page disagree on whether the "P" plan is listed,
and CI-1 asks a person to check some of them; a person checks" (class ``listing``; ruling ci-3-r11 item 2); the
"removed and listed again" and "now lists" alerts below are said only when every listing change is on a changed
report. A plan removed and later listed again, every listing change behind it on a changed report, also alerts once,
because CI-1's ``new_plan`` carries no price or feature, so what they did is hidden (ruling ci-3-r6 item 1): "URGENT (plan relisted): <competitor> — this page's "P" plan was removed and listed
again this week; a person checks. Source: <link>" (the plan named only when the plan rule prints it, else "a plan on
this page"; class ``relisted``; with no usable
link, the link-unusable form). Any plan the page's latest version lists and the week's start did not (its first and
last listing changes both list it, every listing change behind it on a changed report: new, renamed, moved from
another page, re-cased) also alerts once (ruling ci-3-r7 item 1): "URGENT (new plan listed): <competitor> — this page now lists a "P"
plan it did not list at the start of the week; a person checks. Source: <link>" ("a plan" when the plan rule refuses
the name; class ``new_plan``; with no usable
link, the link-unusable form). A plan newly listed on a changed report, later touched by a ``needs_review`` version
and not listed at the end keeps that class: "URGENT (new plan listed): <competitor> — a plan on this page is changed by a version of
this page that CI-1 asks a person to check; a person checks. Source: <link>" (no plan named, no listing claimed;
ruling ci-3-r9 item 3). A feature on a plan is listed or
not by its case variants together (ruling ci-3-r7 item 2): each exact text keeps its own state (before its first
change, the opposite of that change), the item is listed after a version when any text is, and the line prints the
text listed last (or the latest change's text when none is listed at the end); a feature listed at the start and at
the end and never off in between (a re-case) reads "now lists "F" on its "P" plan; only the way its name is written
changed this week." and is never urgent. Limit: a variant with no change this week is not seen, so its listing is
not counted. Every other item
with a change on a ``changed`` report is one line on its NET change, in version order, from the earliest change's
"from" to the latest change's "to": "now lists" always states the latest version and "was" only ever the earliest
"from" of that complete chain. A price back where it started reads "listed the "P" plan at $79/mo during the week
and now lists $109/mo again" (every number a record's); a net price change reads "now lists the "P" plan at $b/mo,
was $a/mo", plus "; in between it listed ..." when there were more versions. A plan reaching this rule has one
listing change ("now lists a plan "P"", "no longer lists the "P" plan"). A feature on a plan or a changelog entry
listed and then not (or the other way round) says so in one line ("listed "F" on its "P" plan during
the week and no longer lists it", "lists "F" as shipped on its changelog, then lists it as removed on its
changelog"); terms back where they started likewise. Such a line is never urgent. Held instead, naming only the page
id ("a person checks"), each reason its own line: an item that a ``needs_review`` version also changes (anywhere in
the week; those changes are never stated), a changelog entry when a later version's changelog is rewritten, and an
item whose versions do not agree (a change not starting where the one before it ended); such a held item keeps each
change's own urgent class, so an urgent change still alerts, with no names.

Lines, in this order of sections (within a section, by the smallest source id):
1. Urgent: an item whose net change is a lower price; a feature in ``lane.ours`` on a plan that the latest version
   lists and the earliest did not; a changelog entry in ``lane.ours`` whose latest entry this week reads "Shipped:",
   whatever the entries before it (all only from ``changed`` reports; ruling ci-3-r5 item 2); a held item (review, rewrite, disagreeing versions, or a
   field the briefing will not print) with a change of either class; every event. Each urgent line is also one
   alert of at most 60 words (a fixed short form, "an item is too long for an alert", with no names, replaces any
   alert that would be longer). A held urgent line stays urgent and alerts with its held text (no names).
   ``alerts`` lists the line alerts in line order, then the numberless alerts of held pages and plans and the
   incomplete-captures alerts, by source ids (with the link; one per page or plan and class), then the link-unusable alerts by source id (``Alert.url``
   None; one per item, page or plan and class, with every source id).
2. Changes: every other net change (a price rise or a price back where it started, a feature in ``lane.not_ours``,
   a feature or plan no longer listed, a plan now listed, a terms change, anything listed and then not). Change lines
   say what the page now lists against the earliest version compared ("now lists", "no longer lists", "was"), never
   that anything is new or was added; "as shipped" and "as removed" are said only of a changelog entry, which itself
   reads "Shipped:" or "Removed:".
3. Proposals (``propose``): CI-2's decision in neutral form, "Proposal <id>: <competitor> <change> is in the lane of
   <agent>'s bar <bar_id>; CI-2 suggests: <suggested bar>" (verbatim or withheld); CI-2's current bar is not printed.
4. Andre decides (``andre_decides``): "Andre decides <id>: <competitor> <change>[, <agent>'s bar <bar_id>]; CI-2's
   reason: <reason>" (verbatim, attributed, or withheld). ``no_gap`` is only counted.
5. A person checks: one line per ``needs_review`` report (the line says how many changes are held, how many are of an
   urgent class and, when any, how many gap-analyst (CI-2) proposals are held with them); a feature now listed that is
   in neither lane list; a page whose chain is incomplete and a plan delisted or relisted (each line ends "; it
   holds a change of an urgent class, alerted without detail." when it does); held lines with no urgent class.
``baseline``, ``no_change`` and ``refused`` reports make no line and are counted.

Duplicates: an identical report, proposal or event given twice is used once (its id in ``duplicates``); when one id
carries different content, every record with that id is dropped (one entry each, above), and so are a proposal and
an event that share an id, compared against every id seen, dropped copies included (ruling ci-3-r9 item 4; report
and change ids hold ``/``, which the other ids cannot). Change lines
with the same text in the same section (the same competitor and the same net change on two pages; held lines of one
report, class and reason, never two reasons) and event lines with the same facts (kind, competitor, counterparty, amount) merge into one line
with every source id and the link of the smallest source id.

The weekly text is capped at ``MAX_WORDS`` words (whitespace-separated tokens, links included): lines are shown in
order while they fit; the first line that does not fit and every line after it are counted as not shown, and the
closing lines give the counts and point to the full list (``Briefing.lines``, keyed by the bundle id). The heading
says "Every item line ends with its source": each ``- `` line does; the heading, section and closing lines carry no
claim about a record. The drop counts are printed by reason, each only when it is not zero: no source link (codes
``no_page``, ``no_link``, ``link_unusable``), unknown change, link mismatch, competitor mismatch, malformed record,
conflicting proposal copies;
then the number of urgent alerts with no usable link.

A malformed bundle raises ValueError and nothing else. The caller's input is never changed. Reordering the input
lists does not change the text, lines or alerts, except that a record whose own id is bad is named by its input
index (``reports[3]``, ``events[3]``) in ``dropped`` and, for an event, in its alert, so those follow the order.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Optional

import change_watcher as cw
import gap_analyst as ga

SEND_ENABLED = False
R_SEND_OFF = "send is OFF: the briefing writer never sends; its output is text only"

MAX_WORDS = 450
MAX_ALERT_WORDS = 60
MAX_RECORDS = 10_000
MAX_PROPOSALS = ga.MAX_CHANGES      # CI-2 writes one record per change, at most 100,000 per call
MAX_EVENTS = 1_000
MAX_LANE = 1_000
MAX_ID = 200
MAX_TEXT = 500          # CI-1's own cap on a plan, feature or terms text; the lane names share it
MAX_SHOWN = 500         # the longest text the briefing prints; a longer one is withheld, never cut
MAX_FIELD = 10_000      # the longest proposal, registry or event text accepted (CI-2's are well under; see below)
MAX_URL = cw.MAX_URL      # 2,048: CI-1's and CI-2's cap on an address
MAX_AMOUNT = 10 ** 13
MAX_CHANGES = 50_000

SECTIONS = ("urgent", "changes", "proposals", "andre_decides", "person_checks")
HEADINGS = {"urgent": "Urgent", "changes": "Changes", "proposals": "Proposals for Andre to approve",
            "andre_decides": "Andre decides", "person_checks": "A person checks"}
URGENT_CLASSES = ("price_cut", "lane_feature", "funding", "acquisition", "incomplete", "relisted", "new_plan",
                  "listing")
# the words an alert prints for its class: what the records show, never an outcome ("price_cut" is a code only)
URGENT_LABELS = {"incomplete": "incomplete captures", "relisted": "plan relisted", "new_plan": "new plan listed", "listing": "plan listing", "price_cut": "lower listed price",
                 "lane_feature": "feature in our lane", "funding": "funding",
                 "acquisition": "acquisition"}
# CI-2's parity-table competitors: the only names the domain check lets through (``Smith.ai``)
PARITY_COMPETITORS = frozenset(c for row in ga.PARITY_TABLE for c in row.competitors)

D_NO_PAGE = "no_page"
D_NO_LINK = "no_link"
D_LINK = "link_unusable"
D_P_CHANGE = "proposal_unknown_change"
D_P_LINK = "proposal_link_mismatch"
D_P_COMPETITOR = "proposal_competitor_mismatch"
D_MALFORMED = "malformed"
D_P_CONFLICT = "proposal_conflict"
DROP_REASONS = {
    D_NO_PAGE: "no page record, so no source link: the line is dropped",
    D_NO_LINK: "the record has no source link: the line is dropped",
    D_LINK: "the source link is not one CI-2 accepts as an evidence link: the line is dropped",
    D_P_CHANGE: "the proposal names a change that is not in this bundle: dropped",
    D_P_LINK: "the proposal's evidence link is not the change record's link: dropped",
    D_P_COMPETITOR: "the proposal names a competitor its change record does not: dropped",
    D_MALFORMED: "the record is not in its producer's form (a field, type or size): dropped, the rest kept",
    D_P_CONFLICT: "copies of one proposal id differ: every copy is dropped, none is used",
}
# the closing line's label per code, printed only when its count is not zero, in this order
DROP_LABELS = (("no source link", (D_NO_PAGE, D_NO_LINK, D_LINK)), ("unknown change", (D_P_CHANGE,)),
               ("link mismatch", (D_P_LINK,)), ("competitor mismatch", (D_P_COMPETITOR,)),
               ("malformed record", (D_MALFORMED,)), ("conflicting proposal copies", (D_P_CONFLICT,)))

BUNDLE_KEYS = frozenset({"bundle_id", "week_of", "reports", "pages", "proposals", "events", "lane"})
PAGE_KEYS = frozenset({"competitor", "url"})
OPTIONAL_PROPOSAL_TEXT = ("evidence_url", "competitor", "agent", "bar_id", "current_bar", "suggested_bar")
PROPOSAL_KEYS = frozenset({"proposal_id", "change_id", "evidence_url", "competitor", "agent", "bar_id", "current_bar",
                           "suggested_bar", "reason", "decision"})
DECISIONS = frozenset({"propose", "no_gap", "andre_decides"})
EVENT_KEYS = frozenset({"event_id", "competitor", "kind", "url", "amount_usd", "counterparty"})
EVENT_KINDS = frozenset({"funding", "acquired", "acquired_by"})
LANE_KEYS = frozenset({"ours", "not_ours"})

# CI-1's change shapes: type -> the allowed key sets (exactly as change_watcher._diff builds them)
CHANGE_SHAPES = {
    "new_plan": ({"type", "plan"},),
    "price_change": ({"type", "plan", "from", "to"},),
    "new_feature": ({"type", "plan", "feature"}, {"type", "feature"}),
    "removed_feature": ({"type", "plan", "feature"}, {"type", "feature"}),
    "removed_plan": ({"type", "plan"},),
    "changelog_rewritten": ({"type"},),
    "terms_change": ({"type", "from", "to"},),
}
REFUSAL_REASONS = frozenset({cw.R_LOGGED_IN, cw.R_ROBOTS, cw.R_TERMS, cw.R_NO_CAPTURE, cw.R_URL_CREDENTIALS,
                             cw.R_LOGIN_WALL, cw.R_URL_UNSAFE})
REVIEW_REASONS = frozenset({cw.R_UNREADABLE, cw.R_REST, cw.R_REWRITTEN, cw.R_ENTRY_DATE, cw.R_KIND, cw.R_ADDRESS,
                            cw.R_NEGATIVE, cw.R_NON_ASCII, cw.R_NOISE_CLAIM})

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_:-]{0,199}", re.ASCII)
_WEEK = re.compile(r"(\d{4})-(\d{2})-(\d{2})", re.ASCII)
_HELD_MARKS = ("://", "www.", "source:")
_SAFE_CHANGE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_:-]{0,199}/v[0-9]{1,7}#[0-9]{1,6}", re.ASCII)
_DOMAINISH = re.compile(r"[A-Za-z]\.[A-Za-z]", re.ASCII)
# in a longer quoted text: a host shape (labels, then a last label of two or more letters: "rival.io", "schema.org";
# not "e.g." or "v1.2"), a path from the root ("/pricing") or two path steps ("a/b/c"; "+/-1" and "allow/block" pass)
_DOMAIN = re.compile(r"(?<![A-Za-z0-9-])[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![A-Za-z0-9-])", re.ASCII)
_PATH = re.compile(r"(?:^|[\s(\[{'\"])/[A-Za-z0-9]|[A-Za-z0-9._~-]/[A-Za-z0-9._~%-]+/", re.ASCII)


@dataclass(frozen=True)
class Line:
    section: str            # one of SECTIONS
    text: str               # the claim, without its link
    url: str                # the one source link printed with it
    source_ids: tuple       # every record behind the line, sorted
    urgent_class: object    # one of URGENT_CLASSES on urgent lines, else None


@dataclass(frozen=True)
class Alert:
    text: str               # at most MAX_ALERT_WORDS words, the link included
    urgent_class: str
    url: Optional[str]      # None on a "link unusable" alert: its record's link is missing or unusable
    source_ids: tuple


@dataclass(frozen=True)
class Briefing:
    bundle_id: str
    text: str               # the weekly briefing, at most MAX_WORDS words
    words: int
    alerts: tuple           # Alert: one per urgent line, then held pages' and plans' alerts, then unlinked ones
    lines: tuple            # every Line, in briefing order (the full list; shown ones first)
    shown: int              # how many of ``lines`` are in ``text``
    dropped: tuple          # (source id, code), sorted; code is a key of DROP_REASONS
    duplicates: tuple       # ids of records given more than once, sorted
    counts: dict            # baseline, no_change, refused, no_gap
    sent: bool = False


def change_id(page_id: str, version: int, n: int) -> str:
    return f"{page_id}/v{version}#{n}"


def report_id(page_id: str, version: int) -> str:
    return f"{page_id}/v{version}"


def send(*_args: object, **_kwargs: object) -> dict:
    """Send is OFF and fails closed: nothing is sent, whatever is passed."""
    return {"sent": False, "reason": R_SEND_OFF}


# ---------------------------------------------------------------- validation
def _page_id(v: object) -> str:
    """Any page id CI-1 accepts (non-empty text of at most ``cw.MAX_ID`` characters, CI-2 a subset of these)."""
    if type(v) is not str or not v or len(v) > cw.MAX_ID:
        raise ValueError(f"page_id must be non-empty text of at most {cw.MAX_ID} characters")
    return v


def _ident(v: object, what: str) -> str:
    if type(v) is not str or not _ID.fullmatch(v):
        raise ValueError(f"{what} must be 1-{MAX_ID} characters: ASCII letters, digits, '_', ':' and '-', "
                         "starting with a letter or digit")
    return v


def _text(v: object, what: str, limit: int = MAX_TEXT) -> str:
    if type(v) is not str or not v or len(v) > limit:
        raise ValueError(f"{what} must be non-empty text of at most {limit} characters")
    return v


def _url_or_none(v: object, what: str):
    if v is None:
        return None
    return _text(v, what, MAX_FIELD)        # a link over MAX_URL is accepted here and unusable in ``usable_link``


def _list(v: object, what: str, limit: int) -> list:
    if type(v) is not list or len(v) > limit:
        raise ValueError(f"{what} must be a list of at most {limit} items")
    return v


def _dict(v: object, keys: frozenset, what: str) -> dict:
    if type(v) is not dict or any(type(k) is not str for k in v) or set(v) != keys:
        raise ValueError(f"{what} must be an object with exactly the fields {sorted(keys)}")
    return v


def _int(v: object, what: str, lo: int, hi: int) -> int:
    if type(v) is not int or not lo <= v <= hi:
        raise ValueError(f"{what} must be a whole number (int) from {lo} to {hi}")
    return v


def _change(c: object) -> dict:
    if type(c) is not dict or any(type(k) is not str for k in c) or type(c.get("type")) is not str:
        raise ValueError("a change must be an object with a text type")
    shapes = CHANGE_SHAPES.get(c["type"])
    if shapes is None or set(c) not in [set(s) for s in shapes]:
        raise ValueError("a change must have exactly CI-1's fields for its type")
    out = {"type": c["type"]}
    for k in ("plan", "feature"):
        if k in c:
            out[k] = _text(c[k], f"change {k}")
    if c["type"] == "price_change":
        out["from"] = _int(c["from"], "price from", -9_999_999, 9_999_999)
        out["to"] = _int(c["to"], "price to", -9_999_999, 9_999_999)
        if out["from"] == out["to"]:
            raise ValueError("a price change changes the price")
    elif c["type"] == "terms_change":
        out["from"] = _text(c["from"], "terms from")
        out["to"] = _text(c["to"], "terms to")
    return out


def _report(r: object) -> dict:
    """A report, already read at the door into a plain dict of CI-1's six fields (see ``_report_fields``)."""
    r = _dict(r, REPORT_KEYS, "a report")
    pid = _page_id(r["page_id"])
    v = _int(r["version"], "version", 0, cw.MAX_VERSION)
    if type(r["status"]) is not str or r["status"] not in cw.STATUSES:
        raise ValueError("report status must be one of CI-1's statuses")
    if type(r["changes"]) is not list or len(r["changes"]) > MAX_CHANGES:
        raise ValueError("report changes must be a sequence")
    reasons = r["reasons"]
    if type(reasons) is not list or any(type(x) is not str for x in reasons):
        raise ValueError("report reasons must be a sequence of text")
    if len(set(reasons)) != len(reasons):
        raise ValueError("a report reason appears twice")
    changes = tuple(_change(c) for c in r["changes"])
    compared_to = r["compared_to"]
    if compared_to is not None:
        _int(compared_to, "compared_to", 0, cw.MAX_VERSION)
        if compared_to >= v:
            raise ValueError("compared_to must be an earlier version")
    st = r["status"]
    if st in ("baseline", "no_change", "refused") and changes:
        raise ValueError(f"a {st} report has no changes")
    if st in ("baseline", "no_change", "changed") and reasons:
        raise ValueError(f"a {st} report has no reasons")
    if st == "changed" and (not changes or any(c["type"] == "changelog_rewritten" for c in changes)):
        raise ValueError("a changed report lists its changes, never a rewritten changelog")
    if st == "refused" and (not reasons or not set(reasons) <= REFUSAL_REASONS):
        raise ValueError("a refused report gives CI-1's refusal reasons")
    if st == "needs_review" and (not reasons or not set(reasons) <= REVIEW_REASONS):
        raise ValueError("a needs_review report gives CI-1's review reasons")
    if (st in ("no_change", "changed")) != (compared_to is not None) and st != "needs_review":
        raise ValueError("compared_to is set exactly on no_change and changed reports (and some reviews)")
    return {"page_id": pid, "version": v, "status": st, "changes": changes, "reasons": tuple(reasons),
            "compared_to": compared_to}


def _proposal(p: object) -> dict:
    p = _dict(p, PROPOSAL_KEYS, "a proposal")
    out = {"proposal_id": _ident(p["proposal_id"], "proposal_id"), "change_id": _text(p["change_id"], "change_id",
                                                                                         MAX_FIELD),
           "reason": _text(p["reason"], "proposal reason", MAX_FIELD)}
    for k in OPTIONAL_PROPOSAL_TEXT:
        out[k] = None if p[k] is None else _text(p[k], f"proposal {k}", MAX_FIELD)
    if type(p["decision"]) is not str or p["decision"] not in DECISIONS:
        raise ValueError("proposal decision must be propose, no_gap or andre_decides")
    if p["decision"] == "propose" and any(out[k] is None for k in OPTIONAL_PROPOSAL_TEXT):
        raise ValueError("a propose record carries its evidence link, competitor, agent, bar and both bar texts")
    out["decision"] = p["decision"]
    return out


def _event(e: object) -> dict:
    e = _dict(e, EVENT_KEYS, "an event")
    out = {"event_id": _ident(e["event_id"], "event_id"),
           "competitor": _text(e["competitor"], "event competitor", MAX_FIELD), "url": _url_or_none(e["url"], "event url")}
    if type(e["kind"]) is not str or e["kind"] not in EVENT_KINDS:
        raise ValueError("event kind must be funding, acquired or acquired_by")
    out["kind"] = e["kind"]
    out["amount_usd"] = None if e["amount_usd"] is None else _int(e["amount_usd"], "amount_usd", 1, MAX_AMOUNT)
    if e["kind"] == "funding":
        if e["counterparty"] is not None:
            raise ValueError("a funding event has no counterparty")
        out["counterparty"] = None
    else:
        out["counterparty"] = _text(e["counterparty"], "event counterparty", MAX_FIELD)
    return out


def _page(pid: object, rec: object) -> dict:
    rec = _dict(rec, PAGE_KEYS, "a page registry entry")
    _page_id(pid)
    return {"competitor": _text(rec["competitor"], "competitor", MAX_FIELD),
            "url": _url_or_none(rec["url"], "page url")}


def _fold(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _lane(v: object) -> tuple:
    v = _dict(v, LANE_KEYS, "lane")
    ours = {_fold(_text(x, "lane feature")) for x in _list(v["ours"], "lane.ours", MAX_LANE)}
    not_ours = {_fold(_text(x, "lane feature")) for x in _list(v["not_ours"], "lane.not_ours", MAX_LANE)}
    if ours & not_ours:
        raise ValueError("a feature is in both lane lists")
    return frozenset(ours), frozenset(not_ours)


def _week(v: object) -> str:
    if type(v) is not str or not _WEEK.fullmatch(v):
        raise ValueError("week_of must be YYYY-MM-DD")
    m = _WEEK.fullmatch(v)
    try:
        date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        raise ValueError("week_of must be a real date") from None
    return v








def _id_or_none(v: object):
    return v if type(v) is str and _ID.fullmatch(v) else None


def _report_key(r: object):
    """A report's id from its plain fields, or None when its page id or version is not well formed."""
    if type(r) is dict and type(r.get("page_id")) is str and 0 < len(r["page_id"]) <= cw.MAX_ID and \
            type(r.get("version")) is int and 0 <= r["version"] <= cw.MAX_VERSION:
        return report_id(r["page_id"], r["version"])
    return None


# ---------------------------------------------------------------- the door (ruling ci-3-r9 item 1)
MAX_INT = 10 ** 15         # the largest integer the door reads (CI-1's prices and versions, CI-3's amounts are far below)
MAX_DEPTH = 32              # the deepest a record may nest (a report's change value sits at depth 4)
MAX_NODES = 1_000           # values in one registry entry, proposal or event (CI-2's records hold about a dozen)
MAX_REPORT_NODES = 8 * MAX_CHANGES + 1_000     # values in one report: up to MAX_CHANGES changes of a few fields
MAX_TOTAL_NODES = 8_000_000                    # values read in one bundle; records past it are malformed
REPORT_KEYS = frozenset({"page_id", "version", "status", "changes", "reasons", "compared_to"})


class _Unreadable(Exception):
    """A record the door will not read: too deep, too large, a key that is not text, or a value of no JSON type."""


def _plain(value: object, max_nodes: int, budget: list) -> object:
    """``value`` as plain JSON values, read ITERATIVELY (no recursion): any Mapping becomes a dict with str keys (a key
    that is not text makes the record unreadable), a list or tuple a list, a str subclass a str; None, bool, int and
    float are kept only as those exact types. At most ``MAX_DEPTH`` levels and ``max_nodes`` values per record, and
    ``budget[0]`` values left for the bundle; past any of them the record is unreadable (``_Unreadable``)."""
    root: list = [None]
    stack = [(value, root, 0, 1)]
    nodes = 0
    while stack:
        x, into, at, depth = stack.pop()
        nodes += 1
        budget[0] -= 1
        if nodes > max_nodes or depth > MAX_DEPTH or budget[0] < 0:
            raise _Unreadable("too deep or too large")
        if x is None or type(x) is bool:
            into[at] = x
        elif type(x) is int:
            if not -MAX_INT <= x <= MAX_INT:               # past it, a value no producer writes (ruling ci-3-r10 item 3)
                raise _Unreadable("an integer out of bounds")
            into[at] = x
        elif type(x) is float:
            if not math.isfinite(x):                       # NaN and infinities: no JSON number
                raise _Unreadable("a number JSON cannot hold")
            into[at] = x
        elif isinstance(x, str):
            into[at] = str.__str__(x)
        elif isinstance(x, Mapping):
            out: dict = {}
            into[at] = out
            for k, v in list(x.items()):
                if not isinstance(k, str):
                    raise _Unreadable("a key that is not text")
                k = str.__str__(k)
                if k in out:
                    raise _Unreadable("two keys read as one")
                out[k] = None
                stack.append((v, out, k, depth + 1))
        elif isinstance(x, (list, tuple)):
            seq: list = [None] * len(x)
            into[at] = seq
            stack.extend((v, seq, i, depth + 1) for i, v in enumerate(x))
        else:
            raise _Unreadable("a value of no JSON type")
    return root[0]


def _read(value: object, max_nodes: int, budget: list):
    """``_plain`` for one record: the plain value, or None when the record is unreadable (it is then malformed)."""
    try:
        return _plain(value, max_nodes, budget)
    except Exception:                               # noqa: BLE001 - this record only
        return None


def _report_fields(r: object, budget: list):
    """A CI-1 report (that exact type) read into a plain dict of its six fields, or None."""
    if type(r) is not cw.VersionReport:
        return None
    try:
        fields = {k: getattr(r, k) for k in REPORT_KEYS}
    except Exception:                               # noqa: BLE001 - this record only
        return None
    return _read(fields, MAX_REPORT_NODES, budget)


def _same(a: object, b: object) -> bool:
    """Two plain records (already read at the door) are the same record: the same exact types all the way down (so
    True is not 1, nor 1.0 1) and equal values, compared ITERATIVELY. Any error reads as "not the same", so it drops
    that id's copies alone (ruling ci-3-r10 item 3)."""
    try:
        stack = [(a, b)]
        while stack:
            x, y = stack.pop()
            if type(x) is not type(y):
                return False
            if type(x) is dict:
                if x.keys() != y.keys():
                    return False
                stack.extend((x[k], y[k]) for k in x)
            elif type(x) is list:
                if len(x) != len(y):
                    return False
                stack.extend(zip(x, y))
            elif x != y:
                return False
        return True
    except Exception:                               # noqa: BLE001 - not the same: the id is dropped whole
        return False


def _shallow_id(record: object, where: str):
    """The id fields of a record the door could not read, from its top level only (text there, else None), so its
    copies still group by id: a report's page id and version, a proposal's or an event's id."""
    out: dict = {}
    try:
        if where == "reports":
            # a CI-1 report, or any record whose page id and version read as plain text and a whole number (a Mapping's
            # keys or an object's attributes), groups with that id's copies (ruling ci-3-r10 item 2)
            if isinstance(record, Mapping):
                pid, v = record.get("page_id"), record.get("version")
            else:
                pid, v = getattr(record, "page_id", None), getattr(record, "version", None)
            out = {"page_id": str.__str__(pid) if isinstance(pid, str) else None, "version": v if type(v) is int else None}
        elif isinstance(record, Mapping):
            k = "proposal_id" if where == "proposals" else "event_id"
            v = record.get(k)
            out = {k: str.__str__(v) if isinstance(v, str) else None}
    except Exception:                               # noqa: BLE001 - no id can be read
        out = {}
    return out


def _shallow(record: object) -> dict:
    """The kind, competitor and address of an event record the door could not read, from its top level only: each a
    str when the record holds text there, else None."""
    out = {"kind": None, "competitor": None, "url": None}
    try:
        if isinstance(record, Mapping):
            for k in out:
                v = record.get(k)
                out[k] = str.__str__(v) if isinstance(v, str) else None
    except Exception:                               # noqa: BLE001 - nothing more can be read
        pass
    return out




# ---------------------------------------------------------------- rendering helpers
def usable_link(url: object) -> bool:
    """Exactly CI-2's evidence-link rule (``gap_analyst._usable``, imported, never copied), on text of at most
    CI-1's 2,048 characters, so CI-3 never judges a producer's link more strictly than the producer does."""
    if type(url) is not str or not url or len(url) > cw.MAX_URL:
        return False
    try:
        return ga._usable(url) is not None
    except Exception:                           # noqa: BLE001 - a link CI-2's reader cannot read is not usable
        return False


plain_link = usable_link        # the name rounds 1-2 used; the same function


def clean(text: str) -> bool:
    """Printable ASCII with none of the held marks: "://", "www." or "source:" (casefolded), and no edge or doubled
    spaces. Any length. A double quote is allowed: ``quoted`` then switches the outer quotes."""
    if not all(" " <= c <= "~" for c in text) or text != text.strip() or "  " in text:
        return False
    low = text.casefold()
    return not any(m in low for m in _HELD_MARKS)


def printable(text: str) -> bool:
    """Clean and at most MAX_SHOWN characters: a text the briefing prints inside quotes."""
    return len(text) <= MAX_SHOWN and clean(text)


def bare(text: str) -> bool:
    """A text printed without quotes (CI-2's agent and bar id): printable and holding no double quote."""
    return printable(text) and '"' not in text


def quoted(text: str) -> str:
    """A printed field in double quotes, or in single curly quotes when it holds a double quote itself (a printable
    field is ASCII, so it never holds a curly quote and the reader always sees where it ends)."""
    return f"‘{text}’" if '"' in text else f'"{text}"'


def _domain_or_path(text: str) -> bool:
    return "/" in text or _DOMAINISH.search(text) is not None


def printable_name(name: str) -> bool:
    """A competitor or counterparty name the briefing prints: printable, and either one of CI-2's parity-table
    competitors exactly (``Smith.ai``) or holding no "/" and no letter-dot-letter (so no bare domain such as
    ``rival.io`` and no path is ever printed as a name)."""
    return printable(name) and (name in PARITY_COMPETITORS or not _domain_or_path(name))


def printable_plan(name: str) -> bool:
    """A plan name the briefing prints: printable, with no "/" and no letter-dot-letter (no exemption)."""
    return printable(name) and not _domain_or_path(name)


def _longest_first(names) -> list:
    return sorted(names, key=lambda x: (-len(x), x))                 # so no name is cut by a shorter one


_PARITY_LONGEST_FIRST = _longest_first(PARITY_COMPETITORS)


def _set_aside(text: str, ordered: list, mark: str) -> str:
    for name in ordered:
        text = text.replace(name, mark)
    return text


def printable_text(text: str, withheld: frozenset, names: frozenset = frozenset()) -> bool:
    """A longer quoted text (a feature, terms, CI-2's reason or suggested bar) the briefing prints: printable; holding
    none of the withheld page ids once the registered competitor names (``names``: the registry's printable names) are
    set aside (such a name is printed anyway, so a withheld id inside one reveals nothing new); and, once CI-2's
    parity-table competitor names are set aside, no host shape and no path shape (``_DOMAIN``, ``_PATH``) in what is
    left. A parity name is read as one letter only where it is not followed by "/" or by "." and a letter, so
    "Podium.com" and "Smith.ai/pricing" keep their host shape and are refused."""
    if not printable(text):
        return False
    hits = [pid for pid in withheld if pid in text]
    if hits:
        # only the names this text holds are set aside, longest first; a NUL mark (no printable text holds one) joins
        # nothing into a withheld id
        named = _set_aside(text, _longest_first(n for n in names if n in text), "\x00")
        if any(pid in named for pid in hits):
            return False
    # a parity name reads as one letter only where it is not followed by "/" or by "." and a letter (ruling ci-3-r4
    # item 3), so "Smith.ai/pricing" and "Podium.com" keep their address shape and are refused
    rest = text
    for name in _PARITY_LONGEST_FIRST:
        rest = re.sub(re.escape(name) + r"(?!/|\.[A-Za-z])", "x", rest)
    return _DOMAIN.search(rest) is None and _PATH.search(rest) is None


def safe_id(text: str) -> bool:
    """A page or change id the briefing prints: the record-id form (ASCII letters, digits, ``_ : -``) for a page id,
    plus CI-2's ``/v<version>#<n>`` tail for a change id. Any other page id (with ``.``, ``/``, ``#``, a space or
    anything else) is withheld from the text; its line keeps its link and its alert."""
    return _SAFE_CHANGE_ID.fullmatch(text) is not None


def _page_ref(pid: str, v: int, named: frozenset = frozenset()) -> str:
    """A page id in the record-id form is printed bare; one that equals a registered competitor name (``named``) is not
    a secret and is printed quoted; any other is withheld."""
    if _ID.fullmatch(pid):
        return f"Page {pid} version {v}"
    if pid in named:
        return f"Page {quoted(pid)} version {v}"
    return f"A watched page (its id is withheld), version {v}"


def _change_ref(pid: str, v: int, n: int, named: frozenset = frozenset()) -> str:
    cid = change_id(pid, v, n)
    if safe_id(cid):
        return f"change {cid}"
    if pid in named:
        return f"change #{n} of page {quoted(pid)} version {v}"
    return "a change on that page (its id is withheld)"


def _page_name(pid: str, named: frozenset = frozenset()) -> str:
    """A page with no version: its id bare in the record-id form, quoted when it is a registered name, else withheld."""
    if _ID.fullmatch(pid):
        return f"Page {pid}"
    if pid in named:
        return f"Page {quoted(pid)}"
    return "A watched page (its id is withheld)"


def _complete(rs: list) -> bool:
    """A page's versions in this bundle form one complete chain: each version CI-1 read (not refused, not unreadable)
    is compared with the version read just before it in this bundle; the first one read is a baseline or is compared
    with a version that is not in the bundle at all (the week's starting point)."""
    present = {r["version"] for r in rs}
    prev = None
    for r in sorted(rs, key=lambda r: r["version"]):
        if r["status"] == "refused" or (r["compared_to"] is None and r["reasons"] == (cw.R_UNREADABLE,)
                                        and not r["changes"]):
            continue                                    # CI-1 did not read it, and never compares with it
        if prev is None:
            if r["compared_to"] is not None and r["compared_to"] in present:
                return False
        elif r["compared_to"] != prev:
            return False
        prev = r["version"]
    return True


def _money(n: int) -> str:
    return f"${n:,}"


def _item_key(c: dict):
    """The item a change is about, on its page: a plan's price, a plan, a feature on a plan, a changelog entry's
    feature, or the terms (None for a rewritten changelog, which touches every changelog entry of its page). A feature
    is keyed by its folded text (``_fold``, the lane test's fold), so case variants are one item (ruling ci-3-r6
    item 3)."""
    t = c["type"]
    if t == "price_change":
        return ("price", c["plan"])
    if t in ("new_plan", "removed_plan"):
        return ("plan", c["plan"])
    if t in ("new_feature", "removed_feature"):
        return ("feature", c["plan"], _fold(c["feature"])) if "plan" in c else ("entry", _fold(c["feature"]))
    if t == "terms_change":
        return ("terms",)
    return None


def _feature_states(changes: list, versions: list):
    """A feature item (its case variants folded together) by version: (listed or not at the week's start and after
    each version, the text to print), or None when a variant's changes do not alternate. Each variant's own changes
    give its state; the item is listed when any variant is (the latest version's listing, by the lane fold). The text
    printed is the variant listed last, or the latest change's text when none is listed at the end."""
    first: dict = {}
    for c in changes:
        first.setdefault(c["feature"], c["type"] != "new_feature")      # listed before its first change
    cur = dict(first)
    states = [any(cur.values())]
    for i, c in enumerate(changes):
        on = c["type"] == "new_feature"
        if cur[c["feature"]] == on:
            return None
        cur[c["feature"]] = on
        if i + 1 == len(changes) or versions[i + 1] != versions[i]:
            states.append(any(cur.values()))
    listed = [c["feature"] for c in changes if cur[c["feature"]]]
    return states, (listed[-1] if listed else changes[-1]["feature"])


def _states(changes: list, listed_type: str):
    """Listed (True) or not, before the first change and after each one; None when a change does not start from the
    state the change before it left (versions that do not agree)."""
    states: list = []
    for c in changes:
        on = c["type"] == listed_type
        if not states:
            states.append(not on)
        elif states[-1] == on:
            return None
        states.append(on)
    return states


def _chain(changes: list):
    """The values of a price or terms item, the first change's ``from`` then each ``to``; None when a change's
    ``from`` is not the value the change before it left."""
    vals = [changes[0]["from"]]
    for c in changes:
        if c["from"] != vals[-1]:
            return None
        vals.append(c["to"])
    return vals


def _lane_line(text: str, feature: str, lane_ours: frozenset, lane_not: frozenset) -> tuple:
    if _fold(feature) in lane_ours:
        return ("urgent", text, "lane_feature")
    if _fold(feature) in lane_not:
        return ("changes", text, None)
    return ("person_checks", text[:-1] + "; it is in neither lane list, so a person checks whether it is in our lane.",
            None)


def _net(key: tuple, changes: list, comp: str, lane_ours: frozenset, lane_not: frozenset, versions: list = ()):
    """One item's NET change over this bundle's versions, in version order: (section, text, urgent class, the quoted
    texts it prints), or None when the versions do not agree. "now lists" always states the latest version; an item
    that ends where it started says so ("... during the week and now lists ... again") and is never urgent. CI-1
    compares versions and cannot see a competitor's history, so nothing is called new, added or launched; "as shipped"
    and "as removed" are said only of a changelog entry, which itself reads "Shipped: ..." or "Removed: ...".
    ``comp`` is the competitor, already quoted."""
    q, kind = quoted, key[0]
    if kind == "price":
        vals = _chain(changes)
        if vals is None:
            return None
        plan, first, last = q(key[1]), vals[0], vals[-1]
        mids = ", then ".join(f"{_money(x)}/mo" for x in vals[1:-1])
        if len(vals) > 2 and last == first:
            return ("changes", f"{comp} listed the {plan} plan at {mids} during the week and now lists "
                    f"{_money(last)}/mo again.", None, [])
        text = f"{comp} now lists the {plan} plan at {_money(last)}/mo, was {_money(first)}/mo" + \
            (f"; in between it listed {mids}." if mids else ".")
        return ("urgent", text, "price_cut", []) if last < first else ("changes", text, None, [])
    if kind == "terms":
        vals = _chain(changes)
        if vals is None:
            return None
        if len(vals) > 2 and vals[-1] == vals[0]:
            mids = ", then ".join(q(x) for x in vals[1:-1])
            return ("changes", f"{comp} listed its terms as {mids} during the week and now lists {q(vals[0])} again.",
                    None, vals)
        return ("changes", f"{comp} now lists its terms as {q(vals[-1])}, was {q(vals[0])}.", None, [vals[0], vals[-1]])
    if kind in ("entry", "feature"):
        # the item is keyed by the folded name; the line prints the latest change's own text, and every variant the
        # week's records hold must pass the printing rules
        name = changes[-1]["feature"]
        variants = sorted({c["feature"] for c in changes})
    if kind == "entry":
        feat, on = q(name), [c["type"] == "new_feature" for c in changes]
        word = {True: "shipped", False: "removed"}
        if on[0] != on[-1]:
            text = (f"{comp} lists {feat} as {word[on[0]]} on its changelog, then lists it as {word[on[-1]]} on its "
                    "changelog.")
        else:
            text = f"{comp} lists {feat} as {word[on[-1]]} on its changelog."
        if not on[-1]:
            return ("changes", text, None, variants)
        # the latest entry this week reads "Shipped:": its lane decides, in any order of entries (ruling ci-3-r5 item 2)
        return _lane_line(text, name, lane_ours, lane_not) + (variants,)
    if kind == "plan":
        st = _states(changes, "new_plan")
        if st is None:
            return None
        if len(st) != 2:                    # more than one listing change: a removal among them holds the plan first
            return None
        plan = q(key[1])
        return ("changes", f"{comp} now lists a plan {plan}." if st[-1] else f"{comp} no longer lists the {plan} plan.",
                None, [])
    fs = _feature_states(changes, versions)                    # a feature on a plan, by version (ruling ci-3-r7 item 2)
    if fs is None:
        return None
    st, name = fs
    feat, plan = q(name), q(key[1])
    if st[0] == st[-1] and not any(x != st[0] for x in st):
        if not st[-1]:
            return None
        return ("changes", f"{comp} now lists {feat} on its {plan} plan; only the way its name is written changed this "
                "week.", None, variants)
    if st[0] == st[-1]:
        text = (f"{comp} no longer listed {feat} on its {plan} plan during the week and now lists it again." if st[0]
                else f"{comp} listed {feat} on its {plan} plan during the week and no longer lists it.")
        return ("changes", text, None, variants)
    if not st[-1]:
        return ("changes", f"{comp} no longer lists {feat} on its {plan} plan.", None, variants)
    return _lane_line(f"{comp} now lists {feat} on its {plan} plan.", name, lane_ours, lane_not) + (variants,)


def _event_text(e: dict) -> str:
    amount = "" if e["amount_usd"] is None else f" for {_money(e['amount_usd'])}"
    comp = quoted(e["competitor"])
    if e["kind"] == "funding":
        return (f'{comp} raised {_money(e["amount_usd"])} in funding.' if e["amount_usd"] is not None
                else f'{comp} announced a funding round.')
    if e["kind"] == "acquired":
        return f'{comp} acquired {quoted(e["counterparty"])}{amount}.'
    return f'{comp} was acquired by {quoted(e["counterparty"])}{amount}.'


def _proposal_text(sid: str, p: dict, ref: str, shown) -> str:
    """CI-2's decision in neutral form: the bar the change is in the lane of, and CI-2's suggested bar verbatim (or
    withheld), never that the change breaks, beats or fails anything. ``shown`` decides whether a CI-2 text prints."""
    sug = (f"CI-2 suggests: {quoted(p['suggested_bar'])}." if shown(p["suggested_bar"])
           else "CI-2's suggested bar is withheld here; a person reads it with the bundle.")
    return (f"Proposal {sid}: {quoted(p['competitor'])} {ref} is in the lane of "
            f"{p['agent']}'s bar {p['bar_id']}; {sug}")


def _andre_text(sid: str, p: dict, ref: str, shown) -> str:
    bar = "" if p["agent"] is None or p["bar_id"] is None else f", {p['agent']}'s bar {p['bar_id']}"
    why = (f"; CI-2's reason: {quoted(p['reason'])}." if shown(p["reason"])
           else "; CI-2's reason is withheld here; a person reads it with the bundle.")
    return f"Andre decides {sid}: {quoted(p['competitor'])} {ref}{bar}{why}"


def _urgent_class(st: str, c: dict, lane_ours: frozenset):
    if st != "changed":
        return None
    if c["type"] == "price_change" and c["to"] < c["from"]:
        return "price_cut"
    if c["type"] == "new_feature" and _fold(c["feature"]) in lane_ours:
        return "lane_feature"
    return None


def _words(text: str) -> int:
    return len(text.split())


def _alert(line: Line) -> Alert:
    label = URGENT_LABELS[line.urgent_class]
    text = f"URGENT ({label}): {line.text} Source: {line.url}"
    if _words(text) > MAX_ALERT_WORDS:
        text = f"URGENT ({label}): an item is too long for an alert; see this week's briefing. Source: {line.url}"
    return Alert(text, line.urgent_class, line.url, line.source_ids)


UNLINKED_PAGE = "a watched page"
UNLINKED_EVENT = "a news item"
CAPTURES = "a person checks this page's captures this week"
UNREAD_EVENT = "a competitor"
EVENT_UNREAD = "an event record could not be read; a person checks"
INCOMPLETE = "this page's captures this week are incomplete; a person checks"
PLANS_HELD = "a person checks this week's changes to a plan on this page"
PLAN_RELISTED = "was removed and listed again this week"
NEW_PLAN_REVIEWED = "a plan on this page is changed by a version of this page that CI-1 asks a person to check; a " \
    "person checks"
PLAN_REVIEWED = "is changed by a version of this page that CI-1 asks a person to check"
PLAN_LISTED_REMOVED = "was listed and then removed this week"
PLAN_REMOVED = "was removed this week"
HELD_REVIEW = "a version of this page that CI-1 asks a person to check changes the same item"
HELD_DISAGREE = "this week's versions of this page do not agree on one item"
HELD_TEXT = "a change holds a name or text the briefing will not print"


def _who(name: Optional[str], fallback: str) -> str:
    """The competitor an alert with no detail names: quoted when printable and digit-free, else the fallback."""
    return quoted(name) if name is not None and printable_name(name) and not any(c.isdigit() for c in name) \
        else fallback


def _held_alert(uc: str, name: Optional[str], what: str, sids: list, url: str) -> Alert:
    """A held page or plan with a change of an urgent class: one alert with its link and no number, price, plan or
    feature, "URGENT (<class>): <competitor> — <what>. Source: <link>" (ruling ci-3-r4 item 1)."""
    text = f"URGENT ({URGENT_LABELS[uc]}): {_who(name, UNLINKED_PAGE)} — {what}. Source: {url}"
    if _words(text) > MAX_ALERT_WORDS:
        text = f"URGENT ({URGENT_LABELS[uc]}): {UNLINKED_PAGE} — {what}. Source: {url}"
    return Alert(text, uc, url, tuple(sorted(sids)))


def _new_plan_alert(name: Optional[str], plan: str, sids: list, url: str) -> Alert:
    """A plan the page's latest version lists and the week's start did not: "URGENT (new plan listed): <competitor> —
    this page now lists a "<plan>" plan it did not list at the start of the week; a person checks. Source: <link>"
    (said of the page, never of the competitor, which may list the plan on another page; the plan named only when the
    plan rule prints it, else "a plan"); no number or price."""
    ref = f"a {quoted(plan)} plan" if printable_plan(plan) else "a plan"
    head = f"URGENT ({URGENT_LABELS['new_plan']}): "
    text = f"{head}{_who(name, UNLINKED_PAGE)} — this page now lists {ref} it did not list at the start of the week; " \
        f"a person checks. Source: {url}"
    if _words(text) > MAX_ALERT_WORDS:
        text = f"{head}{UNLINKED_PAGE} — this page now lists a plan it did not list at the start of the week; a " \
            f"person checks. Source: {url}"
    return Alert(text, "new_plan", url, tuple(sorted(sids)))


def _plan_ref(plan: Optional[str]) -> str:
    """The plan an alert names: quoted only when the plan rule prints it and it holds no digit (an alert with no
    detail states no number), else "a plan"; a changelog entry (no plan) is "its changelog"."""
    if plan is None:
        return "its changelog"
    return f"the {quoted(plan)} plan" if printable_plan(plan) and not any(ch.isdigit() for ch in plan) else "a plan"


def _review_alert(uc: str, name: Optional[str], plan: Optional[str], sids: list, url: str) -> Alert:
    """An urgent-class change seen only on a needs_review version (ruling ci-3-r11 item 1): "URGENT (<class>):
    <competitor> — a version of this page that CI-1 asks a person to check shows a <class> on the "P" plan; a person
    checks. Source: <link>"; never a number."""
    label = URGENT_LABELS[uc]
    head = f"URGENT ({label}): "
    text = f"{head}{_who(name, UNLINKED_PAGE)} — a version of this page that CI-1 asks a person to check shows a " \
        f"{label} on {_plan_ref(plan)}; a person checks. Source: {url}"
    if _words(text) > MAX_ALERT_WORDS:
        text = f"{head}{UNLINKED_PAGE} — a version of this page that CI-1 asks a person to check shows a {label}; a " \
            f"person checks. Source: {url}"
    return Alert(text, uc, url, tuple(sorted(sids)))


def _listing_alert(name: Optional[str], plan: str, sids: list, url: str) -> Alert:
    """A plan whose listing changes this week include one on a needs_review version (ruling ci-3-r11 item 2): one
    alert, no removal or listing asserted: "URGENT (plan listing): <competitor> — this week's captures of this page
    disagree on whether the "P" plan is listed, and CI-1 asks a person to check some of them; a person checks.
    Source: <link>"."""
    head = f"URGENT ({URGENT_LABELS['listing']}): "
    text = f"{head}{_who(name, UNLINKED_PAGE)} — this week's captures of this page disagree on whether " \
        f"{_plan_ref(plan)} is listed, and CI-1 asks a person to check some of them; a person checks. Source: {url}"
    if _words(text) > MAX_ALERT_WORDS:
        text = f"{head}{UNLINKED_PAGE} — this week's captures of this page disagree on whether a plan is listed, and " \
            f"CI-1 asks a person to check some of them; a person checks. Source: {url}"
    return Alert(text, "listing", url, tuple(sorted(sids)))


def _relist_alert(name: Optional[str], plan: str, sids: list, url: str) -> Alert:
    """A plan removed and listed again this week: one alert with its link and no number or price, "URGENT (plan
    relisted): <competitor> — this page's "<plan>" plan was removed and listed again this week; a person checks.
    Source: <link>" (said of the page); the plan is named only when the plan rule prints it ("a plan on this page"
    otherwise), and the competitor as in any alert with no detail."""
    ref = f"this page's {quoted(plan)} plan" if printable_plan(plan) else "a plan on this page"
    head = f"URGENT ({URGENT_LABELS['relisted']}): "
    text = f"{head}{_who(name, UNLINKED_PAGE)} — {ref} {PLAN_RELISTED}; a person checks. Source: {url}"
    if _words(text) > MAX_ALERT_WORDS:
        text = f"{head}{UNLINKED_PAGE} — a plan on this page {PLAN_RELISTED}; a person checks. Source: {url}"
    return Alert(text, "relisted", url, tuple(sorted(sids)))


def _event_alert(uc: str, name: Optional[str], url: Optional[str], eid: str) -> Alert:
    """An event record of a readable kind that could not be read: "URGENT (<class>): <competitor> — an event record
    could not be read; a person checks", with " Source: <link>" only when its link is usable; no other field."""
    who = _who(name, UNREAD_EVENT)
    tail = f". Source: {url}" if url else ""
    text = f"URGENT ({URGENT_LABELS[uc]}): {who} — {EVENT_UNREAD}{tail}"
    if _words(text) > MAX_ALERT_WORDS:
        text = f"URGENT ({URGENT_LABELS[uc]}): {UNREAD_EVENT} — {EVENT_UNREAD}{tail}"
    return Alert(text, uc, url, (eid,))


def _unlinked_alert(uc: str, name: Optional[str], fallback: str, sids: tuple) -> Alert:
    """An urgent record whose link is missing or unusable still alerts, with no link, no number and no other detail:
    only its class and the competitor's name (printed only when printable and digit-free, else the fallback)."""
    text = f"URGENT ({URGENT_LABELS[uc]}): {_who(name, fallback)} — link unusable, a person checks"
    if _words(text) > MAX_ALERT_WORDS:
        text = f"URGENT ({URGENT_LABELS[uc]}): {fallback} — link unusable, a person checks"
    return Alert(text, uc, None, tuple(sorted(sids)))


# ---------------------------------------------------------------- the writer
def brief(bundle: object) -> Briefing:
    """The weekly briefing and the urgent alerts for one bundle (see the module docstring)."""
    try:
        return _brief(bundle)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("the bundle cannot be read") from exc


def _brief(bundle: object) -> Briefing:
    # ---- the door (ruling ci-3-r9 item 1): the bundle's own fields are read into plain values first; each record is
    # read on its own, and one that cannot be read is malformed alone, never the bundle
    budget = [MAX_TOTAL_NODES]
    if not isinstance(bundle, Mapping):
        raise ValueError("the bundle must be an object")
    top: dict = {}
    for k, v in list(bundle.items()):
        if not isinstance(k, str):
            raise ValueError("the bundle's field names must be text")
        top[str.__str__(k)] = v
    b = _dict(top, BUNDLE_KEYS, "the bundle")
    try:
        bundle_id = _ident(_plain(b["bundle_id"], 1, budget), "bundle_id")
        week = _week(_plain(b["week_of"], 1, budget))
        lane_ours, lane_not = _lane(_plain(b["lane"], 4 * MAX_LANE + 8, budget))
    except _Unreadable:
        raise ValueError("the bundle's id, week or lane cannot be read") from None
    if not isinstance(b["pages"], Mapping) or len(b["pages"]) > MAX_RECORDS:
        raise ValueError(f"pages must be an object keyed by page_id, of at most {MAX_RECORDS} entries")
    seqs = {}
    for k, limit in (("reports", MAX_RECORDS), ("proposals", MAX_PROPOSALS), ("events", MAX_EVENTS)):
        if not isinstance(b[k], (list, tuple)) or len(b[k]) > limit:
            raise ValueError(f"{k} must be a list of at most {limit} items")
        seqs[k] = list(b[k])

    dropped: list = []
    duplicates: set = set()
    pages = {}
    for n, (pid, rec) in enumerate(list(b["pages"].items())):  # one entry at a time: a bad entry is dropped alone
        pid = str.__str__(pid) if isinstance(pid, str) else None
        plain = _read(rec, MAX_NODES, budget) if pid is not None else None
        try:
            if pid is None or plain is None or pid in pages:
                raise ValueError("unreadable entry")
            pages[pid] = _page(pid, plain)
        except Exception:                                       # noqa: BLE001 - this entry only
            dropped.append((_id_or_none(pid) or f"pages[{n}]", D_MALFORMED))

    def grouped(records: list, read, id_of, where: str) -> tuple:
        """Every record of one kind, read at the door and grouped by id BEFORE any check (ruling ci-3-r9 item 2):
        {id: [plain or None, ...]} in first-seen order, and the places of records with no well-formed id."""
        groups: dict = {}
        loose: list = []
        for n, rec in enumerate(records):
            plain = read(rec)
            rid = id_of(plain) if plain is not None else id_of(_shallow_id(rec, where))
            if rid is None:
                loose.append((f"{where}[{n}]", rec, plain))
            else:
                groups.setdefault(rid, []).append((rec, plain))
        return groups, loose

    def settle_group(groups: dict, check, conflict_code: str):
        """Identical copies are one record; copies that differ in anything (an unreadable one included) drop the id
        whole, each copy under ``conflict_code``; a lone survivor is then checked. Returns (kept, ids dropped)."""
        kept, lost = [], {}
        for rid, copies in groups.items():
            plains = [p for _, p in copies]
            if len(copies) > 1 and (any(p is None for p in plains) or
                                    any(not _same(p, plains[0]) for p in plains[1:])):
                dropped.extend((rid, conflict_code) for _ in copies)
                lost[rid] = copies
                continue
            if len(copies) > 1:
                duplicates.add(rid)
            try:
                if plains[0] is None:
                    raise ValueError("unreadable record")
                kept.append(check(plains[0]))
            except Exception:                                   # noqa: BLE001 - this record only
                dropped.append((rid, D_MALFORMED))
                lost[rid] = copies[:1]
        return kept, lost

    # reports: a report with a well-formed id dropped as malformed (a bad compared_to, copies that differ, anything
    # else) leaves a hole in its page's chain: that page is read as incomplete (ruling ci-3-r5 item 3)
    r_groups, r_loose = grouped(seqs["reports"], lambda r: _report_fields(r, budget), _report_key, "reports")
    for place, _, _ in r_loose:
        dropped.append((place, D_MALFORMED))
    reports, r_lost = settle_group(r_groups, _report, D_MALFORMED)
    for r in reports:
        r["id"] = report_id(r["page_id"], r["version"])
    bad_reports: dict = {}          # page id -> its report ids dropped as malformed
    for rid, copies in r_lost.items():
        bad_reports.setdefault(rid.rsplit("/v", 1)[0], set()).add(rid)

    # proposals: copies of one id that differ are dropped whole under their own code (ruling ci-3-r9 item 2)
    p_groups, p_loose = grouped(seqs["proposals"], lambda p: _read(p, MAX_NODES, budget),
                                lambda p: _id_or_none(p.get("proposal_id")) if type(p) is dict else None, "proposals")
    for place, _, _ in p_loose:
        dropped.append((place, D_MALFORMED))
    proposals, _ = settle_group(p_groups, _proposal, D_P_CONFLICT)

    # events: grouped by id before they are checked (rulings ci-3-r8 items 3-4, ci-3-r9 items 1-2); every record so
    # dropped is kept to alert from
    e_groups, e_loose = grouped(seqs["events"], lambda e: _read(e, MAX_NODES, budget),
                                lambda e: _id_or_none(e.get("event_id")) if type(e) is dict else None, "events")
    unread: dict = {}               # source id -> [(raw record, plain or None)] behind an event that could not be read
    for place, rec, plain in e_loose:
        dropped.append((place, D_MALFORMED))
        unread[place] = [(rec, plain)]
    events, e_lost = settle_group(e_groups, _event, D_MALFORMED)
    unread.update(e_lost)
    # a proposal and an event sharing an id are both dropped, the id compared against every id seen, dropped copies
    # included (ruling ci-3-r9 item 4); report and change ids hold "/", which the other ids cannot
    clash = set(p_groups) & set(e_groups)
    dropped.extend((p["proposal_id"], D_MALFORMED) for p in proposals if p["proposal_id"] in clash)
    dropped.extend((e["event_id"], D_MALFORMED) for e in events if e["event_id"] in clash)
    for eid in clash:
        if any(e["event_id"] == eid for e in events):
            unread[eid] = e_groups[eid][:1]
    proposals = [p for p in proposals if p["proposal_id"] not in clash]
    events = [e for e in events if e["event_id"] not in clash]

    raw: list = []          # (merge key, section, text, url, source id, urgent class)
    unlinked: list = []     # Alert: an urgent record whose link is missing or unusable
    counts = {"baseline": 0, "no_change": 0, "refused": 0, "no_gap": 0}
    change_at: dict = {}            # change id -> (its report, its place)
    held_proposals: dict = {}       # needs_review report id -> ids of the proposals held with it
    quiet: set = set()              # change ids whose CI-2 texts are withheld: superseded, or their line is held
    held_plans: set = set()         # (page id, plan) held because the plan was delisted or relisted in the week
    # a page id equal to a registered competitor name (one the briefing prints) is not a secret: it is printed, and a
    # quoted text holding it only inside such a name is not withheld for it; any other page id outside the record-id
    # form is never printed and a quoted field holding it is withheld
    names = frozenset(pg["competitor"] for pg in pages.values() if printable_name(pg["competitor"]))
    all_pids = list(pages) + [r["page_id"] for r in reports]
    named = frozenset(pid for pid in all_pids if not _ID.fullmatch(pid) and pid in names)
    withheld = frozenset(pid for pid in all_pids if not _ID.fullmatch(pid) and pid not in names)

    def link_of(pid: str, sids: list, parts=()):
        """The page record when its link is usable; else every source id is dropped with its code and each urgent
        part ((class, ids)) still alerts, with no link (an urgent change never vanishes over a link)."""
        page = pages.get(pid)
        code = D_NO_PAGE if page is None else D_NO_LINK if page["url"] is None else \
            None if usable_link(page["url"]) else D_LINK
        if code is None:
            return page
        dropped.extend((sid, code) for sid in sids)
        for uc, ids in parts:
            if uc is not None:
                unlinked.append(_unlinked_alert(uc, page["competitor"] if page else None, UNLINKED_PAGE, tuple(ids)))
        return None

    # ---- pages: a page's changes are stated only when its versions in this bundle form one complete chain
    by_page: dict = {}
    for r in reports:
        by_page.setdefault(r["page_id"], []).append(r)
    incomplete = {pid for pid, rs in by_page.items() if not _complete(rs)} | set(bad_reports)
    held_alerts: list = []          # Alert: a held page or plan with a change of an urgent class (no detail)

    def hold(pid: str, key: tuple, live: list, text: str, what: str) -> None:
        """One held line (a person checks) for ``live`` (changed-report members) and one numberless alert per
        urgent class among them; with no usable link, the ids are dropped and each class alerts with no link."""
        sids = sorted(m[4] for m in live)
        by_class: dict = {}
        for m in sorted(live, key=lambda m: m[4]):
            by_class.setdefault(_urgent_class("changed", m[3], lane_ours), []).append(m[4])
        parts = sorted(by_class.items(), key=lambda kv: kv[1][0])
        page = link_of(pid, sids, parts)
        if page is None:
            return
        if any(uc is not None for uc, _ in parts):
            text = text[:-1] + "; it holds a change of an urgent class, alerted without detail."
        for sid in sids:
            raw.append((key, "person_checks", text, page["url"], sid, None))
        held_alerts.extend(_held_alert(uc, page["competitor"], what, ids, page["url"]) for uc, ids in parts
                           if uc is not None)

    # ---- items: every change of a changed or needs_review report, grouped by (page, item) in version order
    members: dict = {}              # (page id, item key) -> [(version, place, status, change, change id, report id)]
    rewrites: dict = {}             # page id -> versions whose changelog CI-1 found rewritten
    bad_plans: set = set()          # plan names the plan rule refuses: a CI-2 text naming one is withheld
    gaps: dict = {}                 # incomplete page id -> its members
    for r in reports:
        for n, c in enumerate(r["changes"]):
            cid = change_id(r["page_id"], r["version"], n)
            change_at[cid] = (r, n)
            if "plan" in c and not printable_plan(c["plan"]):
                bad_plans.add(c["plan"])
            m = (r["version"], n, r["status"], c, cid, r["id"])
            key = _item_key(c)
            if r["page_id"] in incomplete:
                gaps.setdefault(r["page_id"], []).append(m)
            elif key is None:
                rewrites.setdefault(r["page_id"], []).append(r["version"])
            else:
                members.setdefault((r["page_id"], key), []).append(m)
    for ms in members.values():
        ms.sort(key=lambda m: (m[0], m[1]))

    # an incomplete chain: nothing about the page's items is stated (ruling ci-3-r4 item 1)
    for pid in incomplete:
        ms = gaps.get(pid, [])
        quiet.update(m[4] for m in ms)
        live = [m for m in ms if m[2] == "changed"]
        text = (f"{_page_name(pid, named)}: this week's captures of this page are incomplete (a version is not in "
                "this bundle, or one was dropped as malformed), so its changes are not stated; a person checks.")
        if live:
            hold(pid, ("captures", pid), live, text, CAPTURES)
            continue
        # no changed version left: the page still gets its one held line, on its report ids (ruling ci-3-r6 item 2)
        # its sources are its kept report ids (its malformed ones only when none is kept); with no usable link the line
        # is not written and nothing more is dropped (the incomplete-captures alert already goes out with no link)
        rids = sorted({r["id"] for r in by_page.get(pid, ())}) or sorted(bad_reports.get(pid, set()))
        page = pages.get(pid)
        if page is not None and page["url"] is not None and usable_link(page["url"]):
            for sid in rids:
                raw.append((("captures", pid), "person_checks", text, page["url"], sid, None))

    # every incomplete page also alerts once, whatever its remaining versions hold: a change that lived only in a
    # missing version is in no record here, but the gap is (ruling ci-3-r4, coordinator follow-up)
    for pid in incomplete:
        rids = tuple(sorted({r["id"] for r in by_page.get(pid, ())} | bad_reports.get(pid, set())))
        page = pages.get(pid)
        if page is not None and page["url"] is not None and usable_link(page["url"]):
            held_alerts.append(_held_alert("incomplete", page["competitor"], INCOMPLETE, list(rids), page["url"]))
        else:
            unlinked.append(_unlinked_alert("incomplete", page["competitor"] if page else None, UNLINKED_PAGE, rids))

    # a plan the latest version lists and the week's start did not (new, renamed, moved, re-cased): CI-1's new_plan
    # carries no price or feature, so one numberless alert (ruling ci-3-r7 item 1; "plan listing" when a listing change
    # behind it is on a needs_review version, ruling ci-3-r11 item 2)
    # the plan's listing changes are read from EVERY version of the complete chain, changed or needs_review (ruling
    # ci-3-r10 item 1, replacing r8 item 2's changed-only scope for these numberless alerts); the numbered lines stay
    # built from changed reports only
    for (pid, key), ms in sorted(members.items(), key=lambda kv: kv[1][0][4]):
        if key[0] != "plan":
            continue
        moves = [m[3]["type"] for m in ms]
        group = [m for (p2, k2), ms2 in members.items() if p2 == pid and k2[0] in ("plan", "price", "feature")
                 and k2[1] == key[1] for m in ms2]
        new_at_end = moves[0] == "new_plan" and moves[-1] == "new_plan"
        relisted = "removed_plan" in moves and "new_plan" in moves[moves.index("removed_plan"):]
        # newly listed on a changed report, then touched by a needs_review version, and not listed at the end: it keeps
        # its class, alerted with no plan and no listing claim, as a price cut is (ruling ci-3-r9 item 3)
        reviewed_later = moves[0] == "new_plan" and moves[-1] != "new_plan" and ms[0][2] == "changed" and \
            any(m[2] != "changed" and m[0] > ms[0][0] for m in group)
        if not (new_at_end or relisted or reviewed_later):
            continue
        ids = sorted(m[4] for m in group)
        page = pages.get(pid)
        linked = page is not None and page["url"] is not None and usable_link(page["url"])
        comp = page["competitor"] if page else None
        if any(m[2] != "changed" for m in ms):
            # a listing change behind it is on a needs_review version: no removal or listing is asserted, one alert for
            # the plan (ruling ci-3-r11 item 2)
            found = [("listing", _listing_alert(comp, key[1], ids, page["url"]) if linked else None)]
        else:
            found = []
            if new_at_end:
                found.append(("new_plan", _new_plan_alert(comp, key[1], ids, page["url"]) if linked else None))
            if relisted:
                # removed and listed again: CI-1's new_plan carries no price or feature, so whatever the plan's price and
                # features did is hidden; one numberless alert (ruling ci-3-r6 item 1), every listing change on a
                # changed report here
                found.append(("relisted", _relist_alert(comp, key[1], ids, page["url"]) if linked else None))
            if reviewed_later:
                found.append(("new_plan", _held_alert("new_plan", comp, NEW_PLAN_REVIEWED, ids, page["url"])
                                          if linked else None))
        for uc, alert in found:
            if alert is not None:
                held_alerts.append(alert)
            else:
                unlinked.append(_unlinked_alert(uc, comp, UNLINKED_PAGE, tuple(ids)))

    # a plan delisted or relisted in the week: every item of that plan is held, per plan, with the true reason
    planned = {(pid, key[1]) for pid, key in members if key[0] in ("price", "feature")}
    for (pid, key), ms in sorted(members.items(), key=lambda kv: kv[1][0][4]):
        if key[0] != "plan":
            continue
        types = [m[3]["type"] for m in ms]
        if "removed_plan" not in types or (len(types) == 1 and (pid, key[1]) not in planned):
            continue                        # never delisted, or delisted once with nothing else said of the plan
        # the reason follows the latest state (ruling ci-3-r5 item 1): listed at the end -> removed and listed again;
        # when a needs_review version changes the plan, nothing of its listing is said (ruling ci-3-r8 item 2)
        reviewed_plan = any(m[2] != "changed" for m in ms)
        why = (PLAN_REVIEWED if reviewed_plan else PLAN_RELISTED if types[-1] == "new_plan" else
               PLAN_LISTED_REMOVED if "new_plan" in types else PLAN_REMOVED)
        group = [m for (p2, k2), ms2 in members.items() if p2 == pid and k2[0] in ("plan", "price", "feature")
                 and k2[1] == key[1] for m in ms2]
        quiet.update(m[4] for m in group)
        live = [m for m in group if m[2] == "changed"]
        held_plans.add((pid, key[1]))
        if live:
            ref = "a plan on it" if reviewed_plan or not printable_plan(key[1]) else f"its {quoted(key[1])} plan"
            hold(pid, ("plan", pid, key[1], why), live,
                 f"{_page_ref(pid, max(m[0] for m in live), named)}: {ref} {why}, so the plan's price and features "
                 "this week are not stated; a person checks.", PLANS_HELD)
    for k in [k for k in members if k[1][0] in ("plan", "price", "feature") and (k[0], k[1][1]) in held_plans]:
        del members[k]

    for (pid, key), own in sorted(members.items(), key=lambda kv: kv[1][0][4]):
        live = [m for m in own if m[2] == "changed"]
        if not live:
            continue                                    # only review changes: the review line counts them
        sids = [m[4] for m in live]
        v, rid = live[-1][0], live[-1][5]
        reviewed = any(m[2] != "changed" for m in own) or \
            (key[0] == "entry" and any(x > live[0][0] for x in rewrites.get(pid, ())))
        page = pages.get(pid)
        comp = page["competitor"] if page is not None else None
        net = None if reviewed else _net(key, [m[3] for m in live], quoted(comp or "x"), lane_ours, lane_not,
                                          [m[0] for m in live])
        if net is None:                                 # held for a person: each change keeps its own class
            by_class: dict = {}
            for m in live:
                by_class.setdefault(_urgent_class("changed", m[3], lane_ours), []).append(m[4])
            parts = sorted(by_class.items(), key=lambda kv: kv[1][0])
        else:
            parts = [(net[2], sids)]
        if len(own) > 1 or net is None:
            quiet.update(sids)
        page = link_of(pid, sids, parts)
        if page is None:
            continue
        if net is None:
            why = HELD_REVIEW if reviewed else HELD_DISAGREE
            for uc, ids in parts:
                for sid in ids:
                    raw.append((("chain", rid, uc, why), "urgent" if uc else "person_checks",
                                f"{_page_ref(pid, v, named)}: {why}, so it is not stated; a person checks.",
                                page["url"], sid, uc))
            continue
        section, text, uc, texts = net
        plan_ok = key[0] not in ("price", "plan", "feature") or printable_plan(key[1])
        if not (printable_name(comp) and plan_ok and all(printable_text(x, withheld, names) for x in texts)):
            quiet.update(sids)                          # held; an urgent class still alerts, with no names
            for sid in sids:
                raw.append((("held", rid, uc, HELD_TEXT), "urgent" if uc else "person_checks",
                            f"{_page_ref(pid, v, named)}: {HELD_TEXT}; a person checks.", page["url"], sid, uc))
            continue
        for sid in sids:
            raw.append((("line", text), section, text, page["url"], sid, uc))

    for p in sorted(proposals, key=lambda x: x["proposal_id"]):
        sid = p["proposal_id"]
        if p["evidence_url"] is None:
            dropped.append((sid, D_NO_LINK))
            continue
        if not usable_link(p["evidence_url"]):
            dropped.append((sid, D_LINK))
            continue
        at = change_at.get(p["change_id"])
        if at is None:
            dropped.append((sid, D_P_CHANGE))
            continue
        rec, place = at
        page = pages.get(rec["page_id"])
        if page is None or page["url"] != p["evidence_url"]:
            dropped.append((sid, D_P_LINK))
            continue
        if page["competitor"] != p["competitor"]:
            dropped.append((sid, D_P_COMPETITOR))
            continue
        if rec["status"] == "needs_review":           # the change is held, so is every proposal about it
            held_proposals.setdefault(rec["id"], []).append(sid)
            continue
        if p["decision"] == "no_gap":
            counts["no_gap"] += 1
            continue
        # the names a proposal line prints bare or as its subject; a quoted text (the reason, the suggested bar) that
        # cannot be printed is withheld from the line, never a reason to hold it
        ids = [p[k] for k in ("agent", "bar_id") if p[k] is not None]
        if not (printable_name(p["competitor"]) and all(bare(x) for x in ids)):
            raw.append((("held", sid), "person_checks",
                        f"Proposal {sid}: holds a name the briefing will not print; a person checks.",
                        p["evidence_url"], sid, None))
            continue
        hush = p["change_id"] in quiet

        def shown(t, hush=hush):
            # CI-2's text prints only when its change's line states that change alone and in full (not superseded by
            # another version of the same item, not held), it names no plan the plan rule refuses, and it passes the
            # quoted-text rule
            return (not hush and not any(pl in t for pl in bad_plans) and printable_text(t, withheld, names))
        ref = _change_ref(rec["page_id"], rec["version"], place, named)
        if p["decision"] == "propose":
            raw.append((("proposal", sid), "proposals", _proposal_text(sid, p, ref, shown), p["evidence_url"], sid,
                        None))
        else:
            raw.append((("andre", sid), "andre_decides", _andre_text(sid, p, ref, shown), p["evidence_url"], sid, None))

    for r in sorted(reports, key=lambda x: x["id"]):
        pid, v, st = r["page_id"], r["version"], r["status"]
        if st in counts:
            counts[st] += 1
            continue
        if st == "needs_review":
            page = link_of(pid, [r["id"]])
            if page is None:
                continue
            urgent = sum(_urgent_class("changed", c, lane_ours) is not None for c in r["changes"])
            held = held_proposals.get(r["id"], [])
            text = (f"{_page_ref(pid, v, named)}: CI-1 asks a person to check it ({len(r['reasons'])} reason(s)); "
                    f"{len(r['changes'])} change(s) held, {urgent} of an urgent class"
                    + (f"; {len(held)} gap-analyst proposal(s) on them held." if held else "."))
            for sid in [r["id"]] + held:
                raw.append((("review", r["id"]), "person_checks", text, page["url"], sid, None))

    for e in sorted(events, key=lambda x: x["event_id"]):
        sid = e["event_id"]
        uc = "funding" if e["kind"] == "funding" else "acquisition"
        if e["url"] is None or not usable_link(e["url"]):
            dropped.append((sid, D_NO_LINK if e["url"] is None else D_LINK))
            unlinked.append(_unlinked_alert(uc, e["competitor"], UNLINKED_EVENT, (sid,)))
            continue
        names = [e["competitor"]] + ([e["counterparty"]] if e["counterparty"] is not None else [])
        if not all(printable_name(x) for x in names):
            raw.append((("held", sid), "urgent", f"Event {sid}: a name the briefing will not print; a person checks.",
                        e["url"], sid, uc))
            continue
        raw.append((("event", e["kind"], e["competitor"], e["counterparty"], e["amount_usd"]), "urgent",
                    _event_text(e), e["url"], sid, uc))

    # an event record dropped as malformed whose copies carry a readable kind still alerts, numberless, once per class
    # among them (rulings ci-3-r7 item 3, ci-3-r8 items 3-4): named and linked only when every copy agrees
    for sid in sorted(unread):
        # each copy as read at the door, or its top level when the door could not read it
        infos = [p if type(p) is dict else _shallow(rec) for rec, p in unread[sid]]
        kinds = {e.get("kind") for e in infos if type(e.get("kind")) is str and e["kind"] in EVENT_KINDS}
        if not kinds:
            continue
        # named (and linked) only when EVERY copy holds the same text there (ruling ci-3-r9 item 4)
        comps = [e.get("competitor") for e in infos]
        urls = [e.get("url") for e in infos]
        name = comps[0] if all(type(c) is str for c in comps) and len(set(comps)) == 1 else None
        url = urls[0] if all(type(u) is str for u in urls) and len(set(urls)) == 1 else None
        for uc in sorted({"funding" if k == "funding" else "acquisition" for k in kinds}):
            alert = _event_alert(uc, name, url if url is not None and usable_link(url) else None, sid)
            (held_alerts if alert.url else unlinked).append(alert)

    lines = _merge(raw)
    # an urgent-class change seen only on a needs_review version of a complete chain: one numberless alert per (page,
    # plan, class), its sources those changes, unless that class is already alerted for that plan (ruling ci-3-r11
    # item 1); the listing classes are covered by the listing alerts above
    covered = set()
    for uc, ids in [(x.urgent_class, x.source_ids) for x in lines if x.section == "urgent"] + \
            [(a.urgent_class, a.source_ids) for a in held_alerts + unlinked]:
        for sid in ids:
            if sid in change_at:
                rec, place = change_at[sid]
                covered.add((rec["page_id"], rec["changes"][place].get("plan"), uc))
    seen_on_review: dict = {}
    for r in sorted(reports, key=lambda x: x["id"]):
        if r["status"] != "needs_review" or r["page_id"] in incomplete:
            continue
        for n, c in enumerate(r["changes"]):
            uc = _urgent_class("changed", c, lane_ours)
            if uc is not None:
                seen_on_review.setdefault((r["page_id"], c.get("plan"), uc), []).append(change_id(r["page_id"],
                                                                                                r["version"], n))
    for (pid, plan, uc), ids in seen_on_review.items():
        if (pid, plan, uc) in covered:
            continue
        page = pages.get(pid)
        comp = page["competitor"] if page else None
        if page is not None and page["url"] is not None and usable_link(page["url"]):
            held_alerts.append(_review_alert(uc, comp, plan, ids, page["url"]))
        else:
            unlinked.append(_unlinked_alert(uc, comp, UNLINKED_PAGE, tuple(sorted(ids))))
    unlinked.sort(key=lambda a: a.source_ids)
    held_alerts.sort(key=lambda a: (a.source_ids, a.urgent_class))
    alerts = tuple(_alert(x) for x in lines if x.section == "urgent") + tuple(held_alerts) + tuple(unlinked)
    text, shown = _render(bundle_id, week, lines, dropped, len(duplicates), counts, len(unlinked))
    return Briefing(bundle_id, text, _words(text), alerts, lines, shown, tuple(sorted(dropped)),
                    tuple(sorted(duplicates)), dict(counts))


def _merge(raw: list) -> tuple:
    groups: dict = {}
    for key, section, text, url, sid, uc in raw:
        k = (section, key)
        if k in groups:
            groups[k]["ids"].append((sid, url))
        else:
            groups[k] = {"section": section, "text": text, "ids": [(sid, url)], "uc": uc}
    out = []
    for g in groups.values():
        ids = sorted(g["ids"])
        out.append(Line(g["section"], g["text"], ids[0][1], tuple(i for i, _ in ids), g["uc"]))
    order = {s: i for i, s in enumerate(SECTIONS)}
    out.sort(key=lambda x: (order[x.section], x.source_ids[0]))
    return tuple(out)


def dropped_summary(dropped) -> str:
    """The closing line's drop counts by reason, each label only when its count is not zero."""
    codes = [c for _, c in dropped]
    parts = [f"{label}: {n}" for label, group in DROP_LABELS if (n := sum(codes.count(c) for c in group))]
    return "Dropped records by reason: " + ("; ".join(parts) if parts else "none") + "."


def _render(bundle_id: str, week: str, lines: tuple, dropped: list, n_dups: int, counts: dict,
            n_unlinked: int) -> tuple:
    head = f"Weekly competitor briefing, week of {week}. Every item line ends with its source."
    def tail(not_shown: int) -> list:
        return [f"Not shown here: {not_shown} line(s). The full list is kept with bundle {bundle_id}.",
                f"{dropped_summary(dropped)} Urgent alerts with no usable link: {n_unlinked}. "
                f"Duplicates merged: {n_dups}. "
                f"No-gap proposals: {counts['no_gap']}. CI-1 versions: {counts['refused']} refused, "
                f"{counts['no_change']} no change, {counts['baseline']} baseline."]
    body, used, shown, section = [], _words(head), 0, None
    budget = MAX_WORDS - _words(" ".join(tail(len(lines))))      # a count is one word whatever its value
    for ln in lines:
        add = []
        if ln.section != section:
            n = sum(1 for x in lines if x.section == ln.section)
            add.append(f"{HEADINGS[ln.section]} ({n}):")
        add.append(f"- {ln.text} Source: {ln.url}")
        w = sum(_words(a) for a in add)
        if used + w > budget:
            break
        body += add
        used += w
        shown += 1
        section = ln.section
    text = "\n".join([head] + body + tail(len(lines) - shown))
    return text, shown
