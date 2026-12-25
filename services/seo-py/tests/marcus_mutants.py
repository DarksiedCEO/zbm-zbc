"""Mutants of Marcus's rules: each is one rule broken on purpose, and the Marcus tests must notice it. Not collected by
pytest. Works on a copy in an empty folder of its own, one process at a time:

    python -B tests/marcus_mutants.py <new work folder> [--file gap.py] [--first 0] [--max-load 12]

It stops before a mutant when the machine's one-minute load is over --max-load, and names the number to go on from.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

SERVICE = Path(__file__).resolve().parents[1]
TESTED_IN = {"text.py": "store", "sources.py": "store", "sites.py": "gap", "kinds.py": "gap"}
# (file, what is there, what the mutant puts in its place, the rule it breaks)
MUTANTS = (
    ('store.py', 'is not None and d > last]', 'is not None and d >= last]', 'gone on the same day'),
    ('store.py', 'for src in {s.proof.source for s in got}', 'for src in read', 'another source makes it gone'),
    ('store.py', 'if x.page.domain != domain and', 'if', 'own pages are backlinks'),
    ('store.py',
     'len(self.referrers(domain)) if looks else None',
     'len(self.referrers(domain))',
     'zero instead of not known'),
    ('store.py', 'b.profile_of in (None, domain)', 'True', 'client export speaks of a rival'),
    ('store.py', 'e.proof.seen_on > gone[d]', 'True', 'old graph record revives a link'),
    ('store.py', 'if max(days) > self.as_of or', 'if', 'future look'),
    ('store.py', 'raise ValueError("this look was already added")', 'pass', 'look twice'),
    ('store.py', 'if rels else None', 'if rels else True', 'unsaid rel is followed'),
    ('store.py',
     'for b in self._batches if b.pages_read)',
     'for b in self._batches)',
     'links counted from a look without pages'),
    ('sources.py', 'if status in (404, 410):', 'if status >= 400:', '503 makes links gone'),
    ('sources.py', 'elif row.get("links_complete") is True:', 'else:', 'partial list is complete'),
    ('sources.py', '| {"nofollow"} if page_rel else rel', 'if page_rel else rel', 'page nofollow ignored'),
    ('sources.py', 'if link.get("path") != "A@/href":', 'if False:', 'images are links'),
    ('sources.py', 'urljoin(urljoin(page, base)', 'urljoin(page', 'base ignored'),
    ('sources.py', 'elif domain != client:', 'else:', 'client links to itself'),
    ('sources.py',
     'text.day_seen(row.get("fetched_at"), finished)',
     'text.day(row.get("fetched_at"))',
     "read after the crawl's end"),
    ('sources.py', 'frozenset({"nofollow"}) if nofollow else', '', 'WAT robots nofollow ignored'),
    ('text.py', '"@" in p.netloc or', '', 'user info accepted'),
    ('text.py', 'if seen != raw:', 'if False:', 'invisible not flagged'),
    ('text.py', 'if _INSTRUCTION.search(fold(seen)):', 'if False:', 'instruction not flagged'),
    ('text.py', '.removeprefix("www.") + path', ' + path', 'www is another page'),
    ('text.py', 'and not k.lower().startswith("utm_")', '', 'tracking kept'),
    ('text.py', 'OLDEST_DAY <= d <= as_of', 'OLDEST_DAY <= d', 'future day'),
    ('sites.py', 'given += 1 / math.sqrt(len(self._out[r]))', 'given += 1', 'link to everybody counts full'),
    ('sites.py',
     'if domain in self._in.get(r, set()) or self.seller_signs(r):',
     'if self.seller_signs(r):',
     'links in return count'),
    ('sites.py', 'len(referrers) <= FEW_REFERRERS', 'True', 'a linked-to directory is a farm'),
    ('sites.py', 'if len(w) >= 2 and not generic(w):', 'if len(w) >= 2:', 'generic words make a seller'),
    ('sites.py', ', *self._titles.get(domain, ())]', ']', 'page text not read for selling'),
    ('sites.py', 'return Standing(None, "Our', 'return Standing(0, "Our', 'unknown standing is 0'),
    ('kinds.py', 'if any("sponsored" in (s.rel or ()) for s in link.latest):', 'if False:', 'rel sponsored ignored'),
    ('kinds.py', 'if len(top) > 1:', 'if False:', 'two kinds guessed'),
    ('gap.py', 'MIN_COMPETITORS = 2', 'MIN_COMPETITORS = 1', 'one competitor is a gap'),
    ('gap.py', 'if own.value is None:', 'if False:', 'gap without a look at the client'),
    ('gap.py',
     'store.referrers(client.domain).keys() | {x.page.domain\n'
     '                                                      for x in store.links_to(client.domain, live=False)}',
     'store.referrers(client.domain).keys()',
     'a lost link is a gap'),
    ('gap.py', 'and d not in names and', 'and', 'a competitor is an opportunity'),
    ('gap.py', 'if signs := sites.seller_signs(d):', 'if signs := ():', 'seller is an opportunity'),
    ('gap.py', 'if elsewhere and not here:', 'if False:', 'same city in another state'),
    ('gap.py', 'key=len, reverse=True)', 'key=len)', 'West Virginia is Virginia'),
    ('gap.py', 'if age > STALE_DAYS:', 'if False:', 'old sighting'),
    ('gap.py', '+ 0.1 * (len(by) - MIN_COMPETITORS)', '', 'more competitors do not matter'),
    ('gap.py', 'return Part(0.4,', 'return Part(1.0,', 'body text counts full'),
    ('gap.py', 'tuple(sorted(good, key=lambda o: (-o.score, o.domain)))', 'tuple(good)', 'not ordered'),
    ('gap.py',
     'if not links:\n        return Part(None, "Relevance',
     'if False:\n        return Part(None, "Relevance',
     'unknown page relevance is 0'),
    ('playbook.py', 's.proof.source == b.source and', '', 'another source dates it'),
    ('playbook.py', '<= link.first_seen and (without', '<= date.max and (without', 'future page date used'),
    ('playbook.py', 'and (without is None or d > without)', '', 'backdated story believed'),
    ('playbook.py', 'if len(says) == 1:', 'if says:', 'changing dates used'),
    ('playbook.py', 'month != UNDATED and', '', 'undated campaign'),
    ('playbook.py',
     '(self.earliest.year, self.earliest.month) != (self.latest.year, self.latest.month)',
     'False',
     'month guessed'),
    ('playbook.py', 'if signs := sites.seller_signs(domain):', 'if signs := ():', 'seller copied'),
    ('playbook.py',
     'domains = tuple(sorted({x.page.domain for x, _ in got}))',
     'domains = tuple(x.page.domain for x, _ in got)',
     'pages counted as sites'),
    ('playbook.py', 'and "reads_as_instruction" not in s.title.flags', '', 'orders become a theme'),
    ('playbook.py', 'if n >= 2)', 'if n >= 1)', 'theme of one site'),
    ('playbook.py',
     'return Dating("before", None,',
     'return Dating("before", link.first_seen,',
     'first look dates it'),
    ('replace.py', 'DEAD_DAYS = 2', 'DEAD_DAYS = 1', 'one failed look is dead'),
    ('replace.py', 'c.proof.seen_on > ok)', 'True)', 'a good look later ignored'),
    ('replace.py',
     'days = sorted({c.proof.seen_on for c in dead})',
     'days = [c.proof.seen_on for c in dead]',
     'same day twice'),
    ('replace.py',
     'DEAD = frozenset({"not_found", ',
     'DEAD = frozenset({"unclear", "not_found", ',
     'timeouts are dead'),
    ('replace.py', 'CLOSED_SITES = 2', 'CLOSED_SITES = 1', 'one voice closes'),
    ('replace.py', 'site.path != "/"', 'False', 'a profile closes the network'),
    ('replace.py', 'and open_ < min(v[0] for v in closed)', '', 'open listing ignored'),
    ('replace.py', 'rivals | {client.domain}', 'frozenset()', "rival's word counts"),
    ('replace.py', 'last.get(t.page.key, t.proof.seen_on) <= t.proof.seen_on', 'True', 'gone client page offered'),
    ('replace.py', 'x.page.domain in rivals or ', '', "rival's page asked"),
    ('replace.py', 'all(s.place == "comment" for s in x.latest) or', '', 'comments asked'),
    ('replace.py', 'x.page.domain in (x.target.domain, client.domain)', 'False', 'own pages'),
    ('replace.py', 'elif service not in pages:', 'elif False:', 'no page of the client'),
    ('replace.py',
     'subject = _subject(x)',
     'subject = _subject(x) + [text.words(s.title.text) for s in x.sightings if s.title]',
     "the page's title decides what is offered"),
    ('replace.py', 'if x.target.domain == client.domain:', 'if False:', 'own dead link'),
    ('mentions.py', 'client.domain in t.links_to or', '', 'a linked page is an unlinked mention'),
    ('mentions.py', 'len(nap.name_key(name).split()) >= 2 and', '', 'a one-word name and a city are enough'),
    ('mentions.py', '(not states or client.state_name in states)', 'True', 'the city of another state'),
    ('mentions.py', '(?<![\\w.-])', '', "another domain ending like the client's"),
    ('mentions.py', '(?![\\w-]|\\.\\w)', '', "another domain starting like the client's"),
    ('mentions.py',
     'if sign == "name" and {"address", "phone"} <= set(v.differences):',
     'if False:',
     'a namesake is the client'),
    ('mentions.py', 'and d not in his and d not in named', 'and d not in named', 'a listed client is missing'),
    ('mentions.py',
     'if t.page.domain == client.domain or t.page.domain in rivals or',
     'if',
     "a rival's own page is a directory"),
    ('mentions.py',
     '    citation_audit.audit({"canonical": record, "listings": []})\n',
     '',
     'an incomplete record passes'),
    ('pacing.py', 'if pages & read if pages else (d in listed or whole):', 'if True:', 'a wider crawl is growth'),
    ('pacing.py',
     'whole = b.profile_of == domain and not b.cut_short',
     'whole = b.profile_of == domain',
     'a cut export after another dates links'),
    ('pacing.py',
     'whole = looks[0].profile_of == domain and not looks[0].cut_short',
     'whole = looks[0].profile_of == domain',
     'a cut first export dates links'),
    ('pacing.py', 'MIN_WEEKS = 4', 'MIN_WEEKS = 3', 'three weeks are enough'),
    ('pacing.py',
     'for rate, weight in sorted(rates):',
     'for rate, weight in sorted(rates, reverse=True)[:1]:',
     'a spike becomes the norm'),
    ('pacing.py', 'allowed = min(float(most), allowed * GROWTH)', 'allowed = float(most)', 'spike instead of ramp'),
    ('pacing.py', 'min(MOST_A_WEEK, max(1,', 'max(0, max(1,', 'no cap'),
    ('pacing.py', 'MIN_RIVALS = 2', 'MIN_RIVALS = 1', 'one rival sets the pace'),
    ('pacing.py', '1] - new_already)', '1])', 'links that came by themselves not counted'),
    ('pacing.py', 'client.services, stems=True)', 'client.services)', 'drain cleaner is not drain cleaning'),
    ('pacing.py', 'client.topics, stems=True)', 'client.topics)', 'plumber is not plumbing'),
    ('pacing.py', 'if own.known < MIN_KNOWN_ANCHORS:', 'if False:', 'a mix judged from nothing'),
    ('pacing.py', 'most = min([TOPIC_SHARE,', 'most = max([TOPIC_SHARE,', 'rivals raise the limit'),
    ('pacing.py',
     'p.disclosed_on_the_page is True and p.marked_sponsored is True',
     'p.disclosed_on_the_page is True or p.marked_sponsored is True',
     'half-open sponsorship'),
    ('pacing.py', 'if p.money_or_goods is True:', 'if False:', 'bought links'),
    ('pacing.py', 'if p.in_return is True:', 'if False:', 'exchange'),
    ('pacing.py',
     'p.site_in_a_network is True or seller_signs',
     'p.site_in_a_network is True',
     'seller signs ignored'),
    ('pacing.py',
     'p.in_bulk_or_by_program is True or p.comment_forum_or_profile is True',
     'p.in_bulk_or_by_program is True',
     'comment spam'),
    ('pacing.py', '== "exact":\n        hit.add', '== "never":\n        hit.add', 'exact-match anchors'),
    ('pacing.py', 'type(getattr(p, name)) is not bool', 'getattr(p, name) is None', 'a no in words is an answer'),
    ('report.py', 'if "reads_as_instruction" in c.flags:', 'if False:', 'an order in a page text is shown'),
    ('report.py', 'personal_data(a.path) or personal_data(said) or', '', 'a phone number in an address is shown'),
    ('report.py',
     '"reads_as_instruction" in text.clean(" ".join(text.words(said))).flags',
     'False',
     'an order in an address is shown'),
    ('report.py', '    if g.client.value is None:\n', '    if False:\n', 'no word on why there is no gap'),
    ('report.py', 'for b in store.batches if b.cut_short]', 'for b in ()]', 'a cut export is not named'),
    ('report.py', 'if total > MOST_ROWS else []', 'if False else []', 'a cut list does not say so'),
    ('report.py', 'sorted(store.refused.items())', '()', 'unread records are not named'),
    ('report.py', '    if s.gap.refused:\n', '    if False:\n', 'refused sites are hidden'),
    ('mentions.py',
     'and d not in his and d not in named',
     'and d not in his',
     'a directory that names the client is missing him'),
    ('replace.py', 'or not _said(x):', 'or False:', 'a status nobody read is a voice'),
    ('sources.py', 'cut_short=crawl.get("complete") is False,', '', 'a stopped crawl looks complete'),
    ('pacing.py', 'hit.add("bought")\n', 'pass\n', 'an open sponsorship is no bought link'),
    ('gap.py', '== {"sponsorship"}:', '== {"never"}:', 'a sponsor page is an opportunity'),
    ('replace.py', 'kind(x).name == "sponsorship" or', '', 'a sponsored link is taken over'),
    ('replace.py',
     'if x.target.domain != client.domain else None',
     '',
     "two directories make the client's pages gone"),
    ('mentions.py', 'text.clean(x.get("status")).text or None', '"open"', 'a status nobody read is said to be open'),
    ('report.py', 'for url, p in x.broken.proofs]', 'for url, p in ()]', 'closed or dead without its source'),
    ('report.py', 'or p.kind == "sponsorship"]', ']', "a competitor's sponsorship is hidden"),
    ('report.py',
     'if silent := sum(x.status_said is None for x in c.found):',
     'if silent := 0:',
     'an unread status is not named'),
)


def outcome(work: Path, first: str) -> str:
    tests = sorted((work / "tests").glob("test_marcus_*.py"), key=lambda t: (first not in t.name, t.name))
    r = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "--noconftest",
                        *map(str, tests)], cwd=work, capture_output=True, text=True, timeout=600,
                       env={**os.environ, "PYTHONPATH": f"{work / 'src'}{os.pathsep}{work / 'tests'}"})
    return {0: "SURVIVED", 1: "killed"}.get(r.returncode, "BROKEN RUN")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("work", type=Path)
    ap.add_argument("--file", default="")
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--max-load", type=float, default=float("inf"))
    a = ap.parse_args()
    work, chosen = a.work.resolve(), [m for m in MUTANTS if a.file in ("", m[0])]
    if os.getloadavg()[0] > a.max_load:
        print(f"load {os.getloadavg()[0]:.1f}: nothing run, go on from --first {a.first}", flush=True)
        return 3
    shutil.copytree(SERVICE, work, ignore=shutil.ignore_patterns("__pycache__", "golden"))
    count = {"killed": 0, "SURVIVED": 0, "BROKEN RUN": 0, "NO MATCH": 0}
    try:
        if outcome(work, "") != "SURVIVED":
            raise SystemExit("the unchanged code does not pass its own tests")
        for n, (name, old, new, rule) in enumerate(chosen[a.first:], a.first):
            if os.getloadavg()[0] > a.max_load:
                print(f"load {os.getloadavg()[0]:.1f}: stopped, go on from --first {n}; so far {count}", flush=True)
                return 3
            path = work / "src" / "marcus" / name
            source = path.read_text(encoding="utf-8")
            got = "NO MATCH"
            if old in source:
                path.write_text(source.replace(old, new, 1), encoding="utf-8")
                got = outcome(work, TESTED_IN.get(name, name.removesuffix(".py")))
                path.write_text(source, encoding="utf-8")
            count[got] += 1
            if got != "killed":
                print(f"{got} {n} {name}: {rule}", flush=True)
    finally:
        shutil.rmtree(work)
    print(f"{len(chosen) - a.first} mutants: {count}", flush=True)
    return 0 if count["killed"] == len(chosen) - a.first else 1


if __name__ == "__main__":
    raise SystemExit(main())

