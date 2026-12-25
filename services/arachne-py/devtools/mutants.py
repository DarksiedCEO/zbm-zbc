"""Does a test fail when a rule is broken? Each mutant is one change to a private copy of this service.

    python devtools/mutants.py [urls store outbound ...]      # exit 1 when a mutant survives or no longer applies

One test process at a time. A mutant counts as killed by a failing test or by running into the time limit."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SERVICE = Path(__file__).resolve().parents[1]
LIMIT_S = 400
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
        ("if pages * size > self.max_bytes:", "if False:"),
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
        ("len(self.path) == 2 and name in", "name in"),
    ]),
    "words": (["test_sitemaps.py"], [
        (r'[^\W\d_]+', r'\w+'), ("if len(a) < ENOUGH or len(b) < ENOUGH:", "if False:"), (">= ALIKE", ">= 0"),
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
        ('urls.gate_key(consent["site"]) == self.seed.gate', "True"),
        ('urls.gate_key(pace["site"]) == self.seed.gate', "True"),
        ("if self.evidence is not None and not self.evidence.may_go_on(self.id):", "if False:"),
        ('return self._stop("WAITING_LEDGER", "ledger")\n        if state', "pass\n        if state"),
        ('todo.append(to) if cost else todo.appendleft(to)', "todo.append(to)"),
        ("steps, cost = self._steps(rows[key])", "steps, cost = self._steps(rows[key])[0], 1"),
    ]),
    "engine ": (["test_patterns.py"], [
        ("trap = None if others else", "trap ="),
        ("copy = not others and", "copy ="),
        ("others = bool(new - own)", "others = False"),
        ("names[key] in shut and key not in known", "names[key] in shut"),
        ("in known - passed]", "in known]"),
        ("in known - passed]", "in set()]"),
        ("while len(line) < 4 and", "while len(line) < 1 and"),
        ("bred=page and key in own", "bred=page"),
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
        ('and not (raw["text_length"] < THIN and not raw["links"])', ""),
        ("if script else None", "if None else None"),
        ('if state == "RENDER" and self.rendering:', "if False:"),
        ('["renders"] >= self.config.max_renders:', '["renders"] >= 10 ** 9:'),
        ("self._settled(row, seen if needed else raw", "self._settled(row, raw"),
    ]),
    "renderer": (["test_renderer.py"], [
        ('"unshare", "--net", "--pid"', '"unshare", "--pid"'),
        ('if request["method"] != "GET":', "if False:"),
        ('if paused.get("frameId") != self.frame:', "if False:"),
        ("if any(host == t or", "if None and any(host == t or"),
        ('if why in ("navigation", "frame"):', "if False:"),
        ("if sum(_below(self.pid).values()) > self.memory:", "if False:"),
        ("            self.guard()\n            if sum(", "            if sum("),
        ("if now >= self.end:", "if False:"),
        ('ask = {"expression": code, "contextId": world,', 'ask = {"expression": code,'),
        ('"event-stream" in', '"no such thing" in'),
        ("os.killpg(leader, signal.SIGKILL)", "pass"),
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
        ("PRAGMA query_only=ON", "PRAGMA query_only=OFF"),
        ('and e["links_total"] <= kept', ""),
        ('if first and first["url"] != r["url"]', "if first"),
        ('"no_such_host" if row["reason"] == "DNS_FAILED" else "unclear"', '"no_such_host"'),
        ("if key in seen:\n                return out, True", "if key in seen:\n                return out, False"),
        ('return {"state": "NOT_CHECKED", "why": "OTHER_HOST"}', "pass"),
    ]),
}


def main(only: list[str]) -> int:
    work, alive, count = Path(tempfile.mkdtemp(prefix="arachne-mutants-")), 0, 0
    try:
        for name, (tests, changes) in MUTANTS.items():
            for old, new in changes if not only or name.strip() in only else []:
                count += 1
                shutil.rmtree(work / "arachne-py", ignore_errors=True)
                shutil.copytree(SERVICE, work / "arachne-py", ignore=shutil.ignore_patterns("__pycache__"))
                path = work / "arachne-py/src/arachne" / f"{name.strip()}.py"
                text = path.read_text()
                if old not in text:
                    print(f"NOT APPLIED {name}: {old!r}")
                    alive += 1
                    continue
                path.write_text(text.replace(old, new, 1))
                run = [sys.executable, "-B", "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"]
                try:
                    code = subprocess.run([*run, *(f"tests/{t}" for t in tests)], cwd=work / "arachne-py",
                                          capture_output=True, timeout=LIMIT_S).returncode
                except subprocess.TimeoutExpired:
                    code = 1
                alive += code != 1
                print(f"{'killed' if code == 1 else f'SURVIVED ({code})'} {name}: {old!r} -> {new!r}", flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"{count} mutants, {alive} not killed")
    return 1 if alive else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
