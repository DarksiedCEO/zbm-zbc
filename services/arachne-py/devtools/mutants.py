"""Does a test fail when a rule is broken? Each mutant is one change to a private copy of this service.

    python devtools/mutants.py [--part 2/8] [urls store outbound ...]    # exit 1: a mutant survives or does not apply

Each set of tests first runs on the unbroken copy. If it does not pass there, or skips anything (no Chrome on this
machine), its mutants are not judged: exit 2.
One test process at a time. A mutant counts as killed by a failing test or by running into the time limit."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SERVICE = Path(__file__).resolve().parents[1]
LIMIT_S = 1800                     # for the unbroken code; a mutant gets four times what that took
ONE_TEST_S = 300
# source file (a trailing space: the same file, other tests) -> (tests that must notice, [(as written, as broken)])
MUTANTS: dict[str, tuple[list[str], list[tuple[str, str]]]] = {
    "urls": (["test_urls.py"], [
        ('port in (None, 443 if scheme == "https" else 80)', "port is None"),
        ('ordered = sorted(pairs, key=lambda p: p.partition("=")[0])', "ordered = sorted(pairs)"),
        ('ordered = sorted(pairs, key=lambda p: p.partition("=")[0])', "ordered = pairs"),
        ("if char in _UNRESERVED else", "if char else"),
        ('if "@" in parts.netloc:', "if False:"),
        ('head.replace("\\\\", "/")', "head"),
        ("> REPEATS_MAX for", ">= REPEATS_MAX for"),
        ('host.removeprefix("www.")', "host"),
        ("if len(url) > MAX_URL:", "if False:"),
    ]),
    "store": (["test_queue.py"], [
        (' AND token=? AND state=?",', " AND ?<>'' AND state=?\","),
        ("coalesce(outcome,'')<>'CARRIED'\"", '0"'),
        ('if row["requests"] >= limit:', 'if row["requests"] > limit:'),
        ("dropped += 1", "pass"),
        ("read_attempts=read_attempts+1", "read_attempts=read_attempts"),
        (" AND state='LEASED' AND sent=1)", " AND state='LEASED')"),
        ('trap = old["state"] == "SKIPPED" and old["reason"] != "ROBOTS"', 'trap = old["state"] == "SKIPPED"'),
        ("if trap and f.skip is None:", "if False:"),
        ("if (pages - free) * size > self.max_bytes:", "if False:"),
        ("if hashlib.sha256(body).hexdigest() != sha:", "if False:"),
        ("PRAGMA synchronous=FULL", "PRAGMA synchronous=NORMAL"),
        (" AND not_before<=?", " AND ?>0"),
        ('self.con.execute("ROLLBACK")', 'self.con.execute("COMMIT")'),
    ]),
    "control": (["test_outbound.py"], [
        ('if row["busy_until"] > now:', "if False:"),
        ("if 0 < ahead <= RETRY_AFTER_MAX:", "if 0 < ahead:"),
        ('wait = max(delay, row["delay"])\n            con.execute', "wait = delay\n            con.execute"),
        ("next_at=max(next_at, ?) WHERE", "next_at=min(next_at, ?) WHERE"),
        ("min(strikes - 1, SOFT_DOUBLINGS)", "strikes - 1"),
        ('strikes, hard = (0, 0) if verdict == "ok" else', 'strikes, hard = (0, row["hard"]) if verdict == "ok" else'),
        ("wait = max(wait, min(retry_after, RETRY_AFTER_MAX))", "pass"),
        ('raise Killed("SWITCHES_UNREADABLE") from None', "return"),
        ("or self.kill_file.exists()", ""),
        ('("host", host)}', "}"),
    ]),
    "robots_rules": (["test_robots_rules.py"], [
        ("max(named or star or [0.0])", "max(named + star or [0.0])"),
        ("if math.isnan(seconds) or seconds < 0:", "if False:"),
        ("star.append(min(seconds, DELAY_MAX))", "star.append(seconds)"),
        ("agents = [*agents, value] if in_agents else [value]", "agents = [value]"),
    ]),
    "outbound": (["test_outbound.py"], [
        ("if min_delay < 1.0 and loopback is None:", "if False:"),
        ('name.endswith(".test")', "name"),
        ('host in self.sites and ip == "127.0.0.1" and port == 80', 'ip == "127.0.0.1"'),
        ('raise OSError("local test run: no names are looked up")', "return system_resolver(host, port)"),
        ("max_redirects=0", "max_redirects=5"),
        ("honor_robots=False, guard=guard", "honor_robots=False, guard=None"),
        ("if not count(purpose):", "if count(purpose) is None:"),
        ("if self.readable is None or kind.startswith(self.readable):", "if True:"),
        ("request.headers.update(self.extra)", "pass"),
        ("300 <= out.status < 500 and out.status != 429", "300 <= out.status < 500"),
        ("fails == ROBOTS_TRIES else", "fails < 0 else"),
        ('verdict = "hard" if out.status in (429, 503) else', 'verdict = "ok" if out.status in (429, 503) else'),
        ("guard()\n            if not holding:", "if not holding:"),
    ]),
    "sitemaps": (["test_sitemaps.py"], [
        ("if len(out) > limit:", "if False:"),
        ("if not d.eof:", "if False:"),
        ("parser.EntityDeclHandler = reader.data, reader.entity", "reader.x = reader.data, None"),
        (">= URLS_MAX:", ">= URLS_MAX * 2:"),
        ("0 < len(value) <= LOC_MAX:", "0 < len(value):"),
    ]),
    "words": (["test_sitemaps.py"], [
        (r'[^\W\d_]+', r'\w+'), ("if len(a) < ENOUGH or len(b) < ENOUGH:", "if False:"), (">= ALIKE", ">= 0"),
    ]),
    "words ": (["test_words.py"], [
        ('if b["place"] == "content"]\n    if main:', 'if True]\n    if main:'),
        ('if b["place"] not in AROUND], "REST"', 'if True], "REST"'),
        ("if basis != other:", "if False:"),
        ('"differs": bool(only_a or only_b)', '"differs": bool(only_a)'),
        ("list(blocks)[:SAMPLES]", "list(blocks)"),
        ("text[:SAMPLE]", "text"),
    ]),
    "engine      ": (["test_incremental.py"], [
        ('and row["status"] == page["status"]:', ":"),
        ("with self.store.tx():                          # looked", "if True:  # looked"),
    ]),
    "extract": (["test_extract.py"], [
        ("self._close_link()                             #", "pass  #"),
        ('if "svg" not in self.silent:', "if True:"),
        ('"iso8859-1": "cp1252"', '"iso8859-1": "iso8859-15"'),
        ("return name if name in ENCODINGS else None", "return name"),
        ("if self.link is not None and len(self.links) < LINKS_MAX:", "if self.link is not None:"),
        ("self.links_total += 1", "self.links_total = len(self.links) + 1"),
        ('if u and not r["body"]', "if u"),
        ('why = "NOT_HTTP" if kind not in ("http", "same_page") else', "why ="),
        ('"UNSAFE_NAME" if UNSAFE.search', '"UNSAFE_NAME" if None and UNSAFE.search'),
        ("alt = _clean(a[\"alt\"] or \"\") if \"alt\" in a else None", 'alt = _clean(a.get("alt") or "")'),
        ("base = _web(url, page.base) or url", "base = url"),
        ("a.setdefault(k, v)", "a[k] = v"),
        ('if place == "header" and any(p[1] == "content" for p in self.places):', "if False:"),
        ("self.places[-1][2] += 1", "pass"),
        ('{*robots.get("robots", []), *robots.get("googlebot", [])}', "{d for v in robots.values() for d in v}"),
    ]),
    "sender": (["test_sender.py"], [
        ('if self.row(store, crawl)["state"] != "WAITING":', "if False:"),
        ("con.execute(\"DELETE FROM parcel WHERE crawl=?\", (crawl,))\n        seq", "pass\n        seq"),
        ('if view["status"] == "received":\n                return view', "if False:\n                return view"),
        ('view["upload_id"] == mine["upload"] or view["next_seq"] == 1', 'view["upload_id"] == mine["upload"]'),
        ('view["upload_id"] == mine["upload"] or view["next_seq"] == 1', "True"),
        ('if before is not None and before["status"] == "ended":', "if False:"),
        ('mine["tries"] + 1 >= TRIES', "False"),
        ('attempt=mine["attempt"] + 1', 'attempt=mine["attempt"]'),
        ('stuck=NULL, attempt=attempt+1"', 'stuck=NULL, attempt=attempt"'),
        ('_id(crawl, upload, part["seq"])', "str(uuid.uuid4())"),
        ('_id(crawl, "open", attempt)', "str(uuid.uuid4())"),
        ('0 < row["next_at"] - store.clock() <= MUCH_LATER', "False"),
        ('not in ("OWN_SITE", "LOCAL_TEST")', 'not in ("OWN_SITE", "LOCAL_TEST", "RECORDED_BASIS")'),
        ("state='COMPLETE' AND urls_dropped=0 AND", "state='COMPLETE' AND"),
        ("state='COMPLETE' AND urls_dropped=0 AND", "urls_dropped=0 AND finished IS NOT NULL AND"),
        ('and row["created"] >= first', ""),
        ("or stuck is not None and now - stuck >= STUCK", ""),
        ("INSERT OR IGNORE INTO notice", "INSERT OR REPLACE INTO notice"),
        ("UPDATE notice SET recorded=1 WHERE key=?", "UPDATE notice SET recorded=recorded WHERE key=?"),
        ('UPDATE notice SET key=\'was \'||key||\' \'||rowid WHERE key LIKE \'door %\'', "UPDATE notice SET key=key"),
        ("self.control.check(tenant=store.tenant, crawl=crawl)", "pass"),
        ("no.code.startswith(ABOUT_THE_CRAWL) or", ""),
        ("raise Closed(no.code, MUCH_LATER)", "raise Refused(no.code)"),
        ("zlib.compressobj(6, zlib.DEFLATED, 31)", "zlib.compressobj(6)"),
    ]),
    "sender ": (["test_coordinator.py"], [
        ("if self.stopping():", "if True:"),
    ]),
    "seo_client": (["test_sender.py"], [
        ("follow_redirects=False", "follow_redirects=True"),
        ('host == "localhost" or host.endswith(".internal")', "True"),
        ("or token == caller_token", ""),
        ("re.fullmatch(r\"seo-[a-z]{3}-[0-9a-f]{40}\", got[\"upload_id\"]) is not None", "True"),
        ("if not _is_view(got):", "if False:"),
        ("_CODE.fullmatch(code)", "code"),
    ]),
    "retention  ": (["test_sender.py"], [
        ('"echo", "parcel")', '"echo")'),
        ('con.execute(f"DELETE FROM parcel WHERE crawl IN ({marks})", old)', "pass"),
    ]),
    "extract  ": (["test_extract.py", "test_reader.py"], [
        ('if tag in ("img", "source") and', 'if tag == "img" and'),
        ('(a.get("type") or "text/css").strip().lower() == "text/css"', "True"),
        ("and href not in self.assets:", ":"),
        ("if len(self.assets) < ASSETS_MAX:", "if True:"),
        ('and self.silent[-1:] == ["style"]:', ":"),
        ('if not t.lstrip().startswith("#")', ""),
        ('not href.lstrip()[:5].lower() == "data:"', "True"),
        ("at = m.end() if bare == m.group(1) else m.end(1)", "at = m.end()"),
        ("|@namespace[^;]*+;?", ""),
        ('rf"/\\*.*?(?:\\*/|\\Z)|', 'rf"'),
        ('rf"|{_CSS_TEXT}", re.I', 'r"", re.I'),
        ('"assets_total": page.assets_total', '"assets_total": len(page.assets)'),
        ('if "onsubmit" in a else None', ""),
    ]),
    "extract ": (["test_extract.py"], [
        ('not in ("button", "reset"):', 'not in ("reset",):'),
        ('if kind in ("submit", "image"):', 'if kind in ("submit",):'),
        ('if a.get("form") is None:', "if True:"),
        ('form["submit_buttons_disabled"] += disabled', "pass"),
        ("self.form_ids.setdefault(a[\"id\"], self.form)", "self.form_ids[a[\"id\"]] = self.form"),
    ]),
    "readers": (["test_extract.py"], [
        ("if left <= 0 or not (readable or writable):", "if False:"),
        ("resource.setrlimit(resource.RLIMIT_AS, (limit, limit))", "pass"),
        ("self.children.remove(child)", "pass"),
    ]),
    "engine": (["test_engine.py", "test_incremental.py", "test_evidence.py", "test_reader.py"], [
        ("if again and row[\"attempts\"] < self.config.tries:", "if again:"),
        ("if row[\"read_attempts\"] > READ_TRIES:", "if False:"),
        ("chain >= self.config.chain_max", "False"),
        ("same >= self.config.same_max", "False"),
        ("trap = None if others else", "trap ="),
        ("urls.repeats(url.path)", "False"),
        ("chain = row[\"chain\"] + 1 if copy else 0", "chain = row[\"chain\"] + 1"),
        ("if self._probed() else 0", ""),
        ('skip="HOPS" if row["hops"] >= self.config.max_hops else None', "skip=None"),
        ('if set(left) != {"QUEUED"}:', "if False:"),
        ('extract["title"] == probe["title"] and', ""),
        ('hard"] >= HARD_MAX', 'hard"] >= 10 ** 6'),
        ("if url.key in out or not (inside or outside):", "if url.key in out:"),
        ("not sampled and self.door.open_to_us(url) is True", "not sampled"),
        ("not sampled and self.door", "self.door"),
        ('said == before["lastmod"] and', ""),
        ('end <= before["fetched_at"] and fresh', "fresh"),
        ("and fresh", ""),
        ("self._hold_the_sitemap_to_its_word(row, facts[\"text_sha\"])", "pass"),
        ("if not self.own_site or", "if"),
        ("(t[\"looks\"] < LOOKS_FIRST or drawn)", "True"),
        ("t[\"looks\"] < LOOKS_MAX and", ""),
        ('urls.gate_key(consent["site"]) == self.seed.gate', "True"),
        ('urls.gate_key(pace["site"]) == self.seed.gate', "True"),
        ("if self.evidence is not None and not self.evidence.may_go_on(self.id):", "if False:"),
        ('return self._stop("WAITING_LEDGER", "ledger")\n        if state', "pass\n        if state"),
        ('todo.append(to) if cost else todo.appendleft(to)', "todo.append(to)"),
        ("steps, cost = self._steps(rows[key])", "steps, cost = self._steps(rows[key])[0], 1"),
    ]),
    "engine ": (["test_patterns.py"], [
        ("copy = not others and", "copy ="),
        ("others = bool(new - own)", "others = False"),
        ("names[key] in shut else None", "names[key] in shut and key not in known else None"),
        ("in known - passed]", "in known]"),
        ("in known - passed]", "in set()]"),
        ("while len(line) < 4 and", "while len(line) < 1 and"),
        ("bred=page and key in own", "bred=page"),
    ]),
    "store  ": (["test_retention.py"], [
        ("PRAGMA secure_delete=ON", "PRAGMA secure_delete=OFF"),
        ("(pages - free) * size", "pages * size"),
        ('self.crawl(previous)["deleted"] is not None', "False"),
    ]),
    "store ": (["test_patterns.py"], [
        (" AND dry>=? AND", " AND ?<0 AND"),
        ('" dry>=9*wet"', '" 1"'),
        ("AND bred=1 AND state='QUEUED'", "AND state='QUEUED'"),
        ("dry = not others and echoes <= 0", "dry = not others"),
        ("if not f.bred:", "if False:"),
    ]),
    "engine  ": (["test_renderer.py"], [
        ('extract["scripts"] == 0', "False"),
        ('t["judged"] >= SAMPLES and', 't["judged"] >= 99 and'),
        ("and not (text < THIN and links < OWN_LINKS)", ""),
        ("count.get(part, 0) * 2 <= max(t[\"seen\"], 2)", "True"),
        (', extract["script_shape"]]', "]"),
        ("if script else None", "if None else None"),
        ('if state == "RENDER" and self.rendering:', "if False:"),
        ('["renders"] >= self.config.max_renders:', '["renders"] >= 10 ** 9:'),
        ("self._settled(row, seen if needed else raw", "self._settled(row, raw"),
    ]),
    "renderer": (["test_renderer.py"], [
        ('"unshare", "--net", "--pid"', '"unshare", "--pid"'),
        ('if request["method"] != "GET":', "if False:"),
        ('if paused.get("frameId") != self.frame:', "if False:"),
        ("if _is(url.host, TRACKERS) and not listed:", "if False:"),
        ("if _is(url.host, TRACKERS) and not listed:", "if _is(url.host, TRACKERS):"),
        ('listed = kind == "script" and', "listed ="),
        ('if kind == "document":                         #', "if False:  #"),
        ("if not listed and url.host not in", "if False and url.host not in"),
        ('self.reach.scripts if kind == "script" else self.reach.data', "self.reach.scripts | self.reach.data"),
        ("> FOREIGN_LENGTH:", "> 10 ** 6:"),
        ("self.out.foreign >= min(FOREIGN_MAX, self.reach.foreign)", "self.out.foreign >= 10 ** 6"),
        ("self.out.foreign >= min(FOREIGN_MAX, self.reach.foreign)", "self.out.foreign >= FOREIGN_MAX"),
        ("or (kind in CONTENT and not measured)", ""),
        ("(kind in CONTENT and not measured)", "(kind in CONTENT)"),
        ("if got.status >= 400 and got.status not in (404, 410):", "if got.status >= 500:"),
        ("and got.status not in (404, 410)", ""),
        ('if kind == "script" and got.status < 300 and', "if False and"),
        ("or len(self.out.refused) < NOTES_MAX", "or True"),
        ("if sum(_below(self.pid).values()) > self.memory:", "if False:"),
        ("            self.guard()\n            if sum(", "            if sum("),
        ("if now >= self.end:", "if False:"),
        ('{"url": "about:blank", "browserContextId": context}', '{"url": "about:blank"}'),
        ("if not whole or isolation", "if isolation"),
        ('or isolation == "page"', ""),
        ("or browser.pages >= PAGES_MAX", ""),
        ("self.browsers.pop(owner, None)\n        while",
         "self.browsers.pop(next(iter(self.browsers), None), None)\n        while"),
        ("len(self.browsers) >= BROWSERS_MAX", "False"),
        ('ask = {"expression": code, "contextId": world,', 'ask = {"expression": code,'),
        ('"event-stream" in {', '"no such thing" in {'),
        ("os.killpg(leader, signal.SIGKILL)", "pass"),
    ]),
    "config": (["test_permission.py"], [
        ("if given is None or gate_key(given", "if given is not None or gate_key(given"),
        ("gate_key(given[\"site\"]) != seed.gate", "False"),
        ('or h.endswith("." + seed.gate) for h in hosts)', "or True for h in hosts)"),
        ('h.endswith("." + seed.gate)', "h.endswith(seed.gate)"),
        ("all(h.endswith(\".test\") for h in (seed.host, *hosts))", "seed.host.endswith(\".test\")"),
    ]),
    "engine   ": (["test_permission.py"], [
        ('"REFUSED", "NO_BASIS")   #', '"RUNNING", None)   #'),
        ('"REFUSED", "NO_BASIS")\n', '"RUNNING", None)\n'),
    ]),
    "engine    ": (["test_renderer.py"], [
        ("if not inside and served is not None and url.key not in served:", "if False:"),
        ('limited = t is not None and t["limited"] > 0', "limited = False"),
        ('self.config.max_foreign_scripts - spent', "self.config.max_foreign_scripts"),
    ]),
    "retention": (["test_retention.py"], [
        ("< before}", "< before + 10 ** 9}"),
        ("max(store.one(_LAST, c)[0] for c in crawls)", "min(store.one(_LAST, c)[0] for c in crawls)"),
        ("not running & set(crawls) and", ""),
        ("WHERE sha NOT IN ({_USED})", ""),
        ('hashlib.sha256(leaf["key"].encode()).hexdigest()', 'leaf["key"]'),
        ("store.one(\"PRAGMA wal_checkpoint(TRUNCATE)\")", "pass"),
        ("probe_sketch=NULL", "probe_sketch=probe_sketch"),
        ("with store.turns.alone():\n        return", "if True:\n        return"),
        ('if r["state"] == "COMPLETE"]', "]"),
        ("rows[complete[crawls - 1] + 1:]", "rows[complete[crawls - 1]:]"),
        ("not 2 <= crawls", "not 1 <= crawls"),
        ("AND sha NOT IN ({others})", ""),
    ]),
    "engine     ": (["test_retention.py"], [
        ("with self.store.turns.working():", "if True:"),
        ('or row["texts_dropped"]:', ":"),
        ('self.store.has(old["raw_sha"])', 'old["raw_sha"] is not None'),
    ]),
    "evidence ": (["test_retention.py"], [
        ("if sha in dropped and not store.has(sha):", "if False:"),
        ('if hashlib.sha256(listed.encode()).hexdigest() != group["digest"]:', "if False:"),
    ]),
    "watcher ": (["test_retention.py"], [
        ("if any(r[extract] and not store.has(r[extract]) for r in (old, new)):", "if False:"),
    ]),
    "reader  ": (["test_retention.py"], [
        ('if row["texts_dropped"]:', "if False:"),
    ]),
    "reader ": (["test_retention.py", "test_renderer.py"], [
        ('if row["deleted"] is not None:', "if False:"),
        ("out | dict.fromkeys(nothing) if gone else out", "out"),
        ('if r["reach"] and json.loads(r["reach"])["content_may_be_missing"]:', "if False:"),
        ("and not lacking and", "and"),
    ]),
    "coordinator": (["test_coordinator.py"], [
        ("(self.last_turn.get(r.tenant, 0), r.served)", "r.served"),
        ("(self.last_turn.get(r.tenant, 0), r.served)", "(self.last_turn.get(r.tenant, 0), 0)"),
        ("(missed + 1,", "(1,"),
        ('row["last_complete"])\n            con', "None)\n            con"),
        ("if state in HELD:", "if False:"),
        ('if row["running"] is not None:\n                return', "if False:\n                return"),
        ("if every_s < PERIOD_MIN:", "if False:"),
        (">= SITES_MAX:", ">= 10 ** 6:"),
        ('r.crawl.leave("REMOVED_FROM_SCHEDULE")', "pass"),
        ("for key in [sites[rank] for sites in due if rank < len(sites)]:", "for key in due[0]:"),
    ]),
    "evidence": (["test_evidence.py"], [
        ("len(self._open(crawl)) <= OPEN_MAX", "True"),
        ('b"\\2" + bytes.fromhex(previous) +', 'b"\\2" +'),
        ('and b["previous_root"] == before', ""),
        ('if row["recorded"] != leaf_of(row):', "if False:"),
        ('if not whole or root_of(leaves, before) != b["root"]:', "if not whole:"),
        ("if self._open(crawl):\n                return False", "if False:\n                return False"),
    ]),
    "watcher": (["test_watcher.py", "test_incremental.py"], [
        ("if rendered else", "if new['rendered_sha'] else"),
        ('and "NEEDED_OK" in (old["render"], new["render"])', "and False"),
        ('("REMOVED" if whole else "UNSEEN")', '"REMOVED"'),
        ('"certain": change != "NEW" or certain', '"certain": True'),
        ("if not _seen(new):\n", "if False:\n"),
        ('and new["status"] in (404, 410)', 'and new["status"] in (404,)'),
    ]),
    "reader": (["test_reader.py"], [
        ('return row["size"] if row else None', "return None"),
        ("PRAGMA query_only=ON", "PRAGMA query_only=OFF"),
        ('and e["links_total"] <= kept', ""),
        ('if first and first["url"] != r["url"]', "if first"),
        ('"no_such_host" if row["reason"] == "DNS_FAILED" else "unclear"', '"no_such_host"'),
        ("if key in seen:\n                return out, True", "if key in seen:\n                return out, False"),
        ('return {"state": "NOT_CHECKED", "why": "OTHER_HOST"}', "pass"),
    ]),
}


# The one test that should notice (a pytest -k expression), for changes whose files take minutes. If it stays green, the
# whole files run after all: this only saves time.
FIRST: dict[str, str] = {
    'with self.store.tx():                          # looked': 'too_many',
    'if again and row["attempts"] < self.config.tries:': 'tried_again',
    'if row["read_attempts"] > READ_TRIES:': 'kills_its_reader_twice',
    'chain >= self.config.chain_max': 'calendar_without_end',
    'same >= self.config.same_max': 'branches_is_cut',
    'trap = None if others else': 'lead_somewhere_else',
    'urls.repeats(url.path)': 'nests_into_itself',
    'chain = row["chain"] + 1 if copy else 0': 'calendar_without_end',
    'if self._probed() else 0': 'after_the_probe',
    'skip="HOPS" if row["hops"] >= self.config.max_hops else None': 'redirect_chain',
    'if set(left) != {"QUEUED"}:': 'exactly_as_many',
    'extract["title"] == probe["title"] and': 'answers_200',
    'hard"] >= HARD_MAX': 'keeps_refusing',
    'if url.key in out or not (inside or outside):': 'other_sites_are_left',
    'not sampled and self.door.open_to_us(url) is True': 'no_request_is_spared',
    'not sampled and self.door': 'did_not_move',
    'said == before["lastmod"] and': 'no_request_is_spared',
    'end <= before["fetched_at"] and fresh': 'date_of_today',
    'and fresh': 'date_of_today',
    'self._hold_the_sitemap_to_its_word(row, facts["text_sha"])': 'one_lie',
    'if not self.own_site or': 'pretends_to_be_a_browser',
    '(t["looks"] < LOOKS_FIRST or drawn)': 'how_the_sample',
    't["looks"] < LOOKS_MAX and': 'how_the_sample',
    'urls.gate_key(consent["site"]) == self.seed.gate': 'pretends_to_be_a_browser',
    'urls.gate_key(pace["site"]) == self.seed.gate': 'agreed_pace',
    'if self.evidence is not None and not self.evidence.may_go_on(self.id):': 'goes_away',
    'return self._stop("WAITING_LEDGER", "ledger")\n        if state': 'no_record_no_request',
    'todo.append(to) if cost else todo.appendleft(to)': 'place_in_the_site',
    'steps, cost = self._steps(rows[key])': 'place_in_the_site',
    'extract["scripts"] == 0': 'add_nothing',
    't["judged"] >= SAMPLES and': 'add_nothing',
    'and not (text < THIN and links < OWN_LINKS)': 'full_menu',
    'count.get(part, 0) * 2 <= max(t["seen"], 2)': 'full_menu',
    ', extract["script_shape"]]': 'one_script_more',
    'if script else None': 'empty_without_its_scripts',
    'if state == "RENDER" and self.rendering:': 'add_nothing',
    '["renders"] >= self.config.max_renders:': 'budget_for_renders',
    'self._settled(row, seen if needed else raw': 'empty_without_its_scripts',
    '"unshare", "--net", "--pid"': 'no_way_out',
    'if request["method"] != "GET":': 'every_way_out',
    'if paused.get("frameId") != self.frame:': 'every_way_out',
    'if _is(url.host, TRACKERS) and not listed:': 'every_way_out or may_be_a_tracker',
    'listed = kind == "script" and': 'may_be_a_tracker',
    'if kind == "document":                         #': 'sends_the_visitor',
    'if not listed and url.host not in': 'nowhere_else',
    'self.reach.scripts if kind == "script" else self.reach.data': 'nowhere_else or only_data',
    '> FOREIGN_LENGTH:': 'messenger',
    'self.out.foreign >= min(FOREIGN_MAX, self.reach.foreign)': 'messenger or crawl_as_a_whole',
    'or (kind in CONTENT and not measured)': 'unjudgeable',
    '(kind in CONTENT and not measured)': 'unjudgeable',
    'if got.status >= 400 and got.status not in (404, 410):': 'unjudgeable',
    'and got.status not in (404, 410)': 'unjudgeable',
    'if kind == "script" and got.status < 300 and': 'unjudgeable',
    'or len(self.out.refused) < NOTES_MAX': 'fill_the_disk',
    'if sum(_below(self.pid).values()) > self.memory:': 'memory_limit',
    '            self.guard()\n            if sum(': 'kill_switch_ends_it',
    'if now >= self.end:': 'never_ends',
    '{"url": "about:blank", "browserContextId": context}': 'share_a_chrome',
    'if not whole or isolation': 'after_a_failure',
    'or isolation == "page"': 'after_a_failure',
    'or browser.pages >= PAGES_MAX': 'after_a_failure',
    'self.browsers.pop(owner, None)\n        while': 'share_a_chrome or wait_for_their_crawl',
    'len(self.browsers) >= BROWSERS_MAX': 'wait_for_their_crawl',
    'ask = {"expression": code, "contextId": world,': 'every_way_out',
    '"event-stream" in {': 'every_way_out or unjudgeable',
    'os.killpg(leader, signal.SIGKILL)': 'after_a_failure',
    'if not inside and served is not None and url.key not in served:': 'messenger',
    'limited = t is not None and t["limited"] > 0': 'judged_by_samples',
    'self.config.max_foreign_scripts - spent': 'crawl_as_a_whole',
    'if r["reach"] and json.loads(r["reach"])["content_may_be_missing"]:': 'unjudgeable',
    'and not lacking and': 'messenger',
}


def run_tests(work: Path, tests: list[str], limit_s: float, only: str = "") -> tuple[int, str]:
    command = [sys.executable, "-B", "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"]
    command += ["-k", only] if only else []
    try:
        done = subprocess.run([*command, *(f"tests/{t}" for t in tests)], cwd=work / "arachne-py", capture_output=True,
                              text=True, timeout=limit_s)
    except subprocess.TimeoutExpired:
        return 1, "time limit"
    return done.returncode, done.stdout.strip().rpartition("\n")[2]


def fresh(work: Path) -> None:
    shutil.rmtree(work / "arachne-py", ignore_errors=True)
    shutil.copytree(SERVICE, work / "arachne-py", ignore=shutil.ignore_patterns("__pycache__"))


def main(argv: list[str]) -> int:
    part, parts = 1, 1
    if argv[:1] == ["--part"]:
        part, parts = (int(n) for n in argv[1].split("/"))
        argv = argv[2:]
    if not 1 <= part <= parts:
        raise SystemExit("--part I/N, I from 1 to N")
    chosen = [(name, tests, old, new) for name, (tests, changes) in MUTANTS.items() for old, new in changes
              if not argv or name.strip() in argv][part - 1::parts]
    work, alive, unjudged, sound = Path(tempfile.mkdtemp(prefix="arachne-mutants-")), 0, 0, {}
    limit: dict[tuple[str, ...], float] = {}
    try:
        for name, tests, old, new in chosen:
            fresh(work)
            if tuple(tests) not in sound:
                began = time.monotonic()
                code, last = run_tests(work, tests, LIMIT_S)
                sound[tuple(tests)] = code == 0 and "skipped" not in last
                limit[tuple(tests)] = max(120, 4 * (time.monotonic() - began))
                print(f"baseline {' '.join(tests)}: {last}", flush=True)
                fresh(work)
            path = work / "arachne-py/src/arachne" / f"{name.strip()}.py"
            text = path.read_text()
            if not sound[tuple(tests)]:
                unjudged += 1
                print(f"NOT JUDGED {name.strip()}: {old!r}")
            elif old not in text:
                alive += 1
                print(f"NOT APPLIED {name.strip()}: {old!r}")
            else:
                path.write_text(text.replace(old, new, 1))
                code = run_tests(work, tests, ONE_TEST_S, FIRST[old])[0] if old in FIRST else 0
                if code != 1:
                    code, _ = run_tests(work, tests, limit[tuple(tests)])
                alive += code != 1
                verdict = "killed" if code == 1 else f"SURVIVED ({code})"
                print(f"{verdict} {name.strip()}: {old!r} -> {new!r}", flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"{len(chosen)} mutants, {alive} not killed, {unjudged} not judged")
    return 2 if unjudged else 1 if alive else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
