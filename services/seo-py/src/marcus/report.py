"""
The client's section on links: what we looked at, the opportunities with their proof, the pace, what is always refused
and what is not known. Deterministic; built only from the store and the owner's confirmed record.

Everything a page said is untrusted: escaped by the client report's own functions, bounded, and withheld when it looks
like personal data or reads as an instruction. A proof address whose path is withheld is shown by its host. The section
promises no ranking, no traffic and no answer from any site, and it never says "all links".
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import client_report
from agents.prompt_guard import personal_data
from marcus import gap, mentions, pacing, playbook, replace, text
from marcus.sites import Client, Sites
from marcus.store import SEEN_ONLY, LinkStore, Proof

VERSION = "marcus-section/1"
MOST_ROWS = 20
NO_PROMISE = ("These are chances to earn links, in the order we would work on them. We promise no ranking, no traffic "
              "and no answer from any site. Nobody has been contacted.")
NOT_DONE = "A link counts as won only after a later look has seen it."
NOT_COPIED = "We buy no links, so we do not copy this."
WITHHELD_PATH = "(rest of the address withheld)"


@dataclass(frozen=True)
class Section:
    client: Client
    as_of: str
    looks: tuple[tuple[str, str, str], ...]
    gap: gap.Gap
    playbooks: tuple[playbook.Playbook, ...]
    replacements: replace.Replacements
    unlinked: tuple[mentions.Mention, ...]
    citations: mentions.Citations
    plan: pacing.Plan
    anchors: pacing.AnchorRule
    unknown: tuple[str, ...]


def build(store: LinkStore, client: Client, record: dict, competitors: Iterable[str]) -> Section:
    sites, rivals = Sites(store), tuple(competitors)
    g, pace = gap.find(sites, client, rivals), pacing.plan(store, client, rivals)
    return Section(client, store.as_of.isoformat(),
                   tuple((b.source, b.dataset, b.day.isoformat()) for b in store.batches), g,
                   tuple(playbook.read(sites, client, c.what.rsplit(" ", 1)[1]) for c in g.competitors),
                   replace.find(sites, client, rivals), mentions.unlinked(sites, client, record, rivals),
                   mentions.citations(sites, client, record, rivals), pace,
                   pacing.anchor_rule(store, client, rivals), _unknown(store, g, pace))


def _unknown(store: LinkStore, g: gap.Gap, pace: pacing.Plan) -> tuple[str, ...]:
    out = [SEEN_ONLY]
    out += [c.sentence() for c in (g.client, *g.competitors) if c.value is None]
    if g.client.value is None:
        out.append("Without a look at the links to your own site we name no gap: any of these sites may link to you "
                   "already.")
    parts = [k for k in gap.WEIGHTS if any(o.parts[k].value is None for o in g.opportunities)]
    if parts:
        out.append(f"For some sites we do not know: {', '.join(parts)}. That counts against them in the order.")
    out += [v.why for v in (pace.client, *pace.rivals) if v.per_week is None and v.why]
    out += [f"{b.source}, {b.dataset}: it stopped at a limit, so what is missing from it means nothing."
            for b in store.batches if b.cut_short]
    out += [f"Records we could not read and left out: {n} ({why})." for why, n in sorted(store.refused.items())]
    if not any(isinstance(x.get("status"), str) and x["status"].strip() for t in store.texts() for x in t.listings):
        out.append("Whether a business has closed: no directory entry we read says so either way.")
    out.append("When a link was earned is known only where a note beside it says so.")
    return tuple(out)


def shown(value: str) -> str:
    """Text from a page, ready for Markdown."""
    c = text.clean(value, client_report.TEXT_MAX)
    if "reads_as_instruction" in c.flags:
        return "[withheld: reads as an instruction]"
    return client_report.md(client_report.safe_text(c.text))


def shown_address(url: str | None) -> str:
    a = text.address(url) if url is not None else None
    if a is None:
        return "page not known"
    said = client_report.unquote(a.path)
    if personal_data(a.path) or personal_data(said) or \
            "reads_as_instruction" in text.clean(" ".join(text.words(said))).flags:
        return f"{client_report.md_code(a.host)} {WITHHELD_PATH}"
    return client_report.md_code(a.url if len(a.url) <= client_report.TEXT_MAX else f"{a.url[:150]}…")


def _proof(p: Proof) -> str:
    kept = f", kept page {p.snapshot_sha256[:12]}" if p.snapshot_sha256 else ""
    return f"seen {p.seen_on.isoformat()}, {client_report.md(p.source)} {client_report.md_code(p.dataset)}{kept}"


def _said(c: mentions.Citation) -> str:
    return f"; the entry itself says: {shown(c.status_said)}" if "status" in c.differences and c.status_said else ""


def _more(rows: list[str], total: int) -> list[str]:
    return [*rows, *([f"- and {total - MOST_ROWS} more, not shown here"] if total > MOST_ROWS else []), ""]


def markdown(s: Section) -> str:
    md, code = client_report.md, client_report.md_code
    out = ["## Links from other sites", "", NO_PROMISE, "", f"Judged on {s.as_of}.", "", "### What we looked at", ""]
    out += [f"- {md(src)}, {code(ds)}, {d}" for src, ds, d in s.looks] or ["- nothing yet"]
    out += ["", *(f"- {md(c.sentence())}" for c in (s.gap.client, *s.gap.competitors)), ""]
    out += ["### Sites that link to your competitors and not to you", ""]
    rows = []
    for o in s.gap.opportunities[:MOST_ROWS]:
        rows += [f"- {code(o.domain)} links to {len(o.competitors)} of your competitors ({md(o.kind.name)})"]
        rows += [f"  - {md(p.why)}" for p in o.parts.values()]
        rows += [f"  - Proof: link to {code(c)} on {shown_address(page)}, {_proof(p)}" for c, page, p in o.proofs]
    out += _more(rows or ["- none that we can name"], len(s.gap.opportunities))
    if s.gap.refused:
        out += ["Left out, because we do not take links from such sites:", ""]
        out += _more([f"- {code(r.domain)}: {md('; '.join(r.why))}" for r in s.gap.refused[:MOST_ROWS]],
                     len(s.gap.refused))
    out += ["### How your competitors earned links", ""]
    for b in s.playbooks:
        good = [p for p in b.plays if p.how_to_copy is not None or p.kind == "sponsorship"][:5]
        out += [f"**{code(b.competitor)}**", ""]
        for p in good:
            when = "at a time we do not know" if p.month == playbook.UNDATED else f"in {p.month}"
            theme = f"; shared subject: {', '.join(shown(t) for t in p.themes)}" if p.themes else ""
            out.append(f"- {len(p.sites)} {p.kind} site(s) {when}{theme}. {p.how_to_copy or NOT_COPIED}")
            url, d, proof = p.links[0]
            out.append(f"  - For example {shown_address(url)} ({md(d.note)}), {_proof(proof)}")
        out += [*([] if good else ["- nothing we can explain yet"]), ""]
    r = s.replacements
    out += ["### Dead links your pages could replace", ""]
    rows = []
    for x in r.fits[:MOST_ROWS]:
        rows.append(f"- {shown_address(x.link.page.url)} has a link that {md(x.broken.why)}. It was about "
                    f"{md(x.service)}; your page {shown_address(x.client_page.url)} covers that.")
        rows.append(f"  - Proof: {_proof(x.link.proof)}; the lost page: {shown_address(x.link.target.url)}")
        rows += [f"  - Shown by {shown_address(url)}, {_proof(p)}" for url, p in x.broken.proofs]
        if x.unexplained:
            rows.append(f"  - Check first, the link also says: {', '.join(shown(w) for w in x.unexplained[:10])}")
    out += _more(rows or ["- none that fits what you offer"], len(r.fits))
    if r.own:
        out += ["Links to pages of yours that are gone (a redirect on your own site repairs them):", ""]
        out += _more([f"- {shown_address(x.target.url)}, linked from {shown_address(x.page.url)}"
                      for x, _ in r.own[:MOST_ROWS]], len(r.own))
    out += ["### Pages that name you without a link", ""]
    out += _more([f"- {shown_address(m.page.url)}: {md(m.why)} ({_proof(m.proof)})" for m in s.unlinked[:MOST_ROWS]]
                 or ["- none seen"], len(s.unlinked))
    out += ["### Your entries in directories", ""]
    c = s.citations
    wrong = [x for x in c.found if x.verdict != "correct"]
    out += [f"Entries read: {len(c.found)}, correct in what we could compare: {len(c.found) - len(wrong)}.", ""]
    if silent := sum(x.status_said is None for x in c.found):
        out += [f"For {silent} of them we did not read whether the entry is marked open or closed.", ""]
    out += _more([f"- {shown_address(x.page.url)}: {md(x.verdict.replace('_', ' '))}; differs in "
                  f"{md(', '.join(x.differences) or 'nothing we can compare')}"
                  f"{_said(x)} ({_proof(x.proof)})"
                  for x in wrong[:MOST_ROWS]], len(wrong))
    out += _more([f"- {code(d)} lists {len(by)} of your competitors; we read no entry of yours there; check before "
                  f"asking ({_proof(p)})" for d, by, p in c.missing[:MOST_ROWS]], len(c.missing))
    out += [f"- {code(d)} holds more than one entry of yours" for d in c.several]
    out += ["", "### A natural pace", "", md(s.plan.why), "", "| Week | New linking sites at most |", "|---|---|"]
    out += [f"| {i} | {n} |" for i, n in enumerate(s.plan.weeks, 1)]
    out += ["", "Links that come by themselves count too.", "", f"Link words: {md(s.anchors.why)}", "",
            "### What we never do", "", *(f"- {md(v)}" for v in pacing.REFUSED.values()), "",
            "### What is not known", "", *(f"- {md(u)}" for u in s.unknown), "", NOT_DONE, ""]
    return "\n".join(out)
