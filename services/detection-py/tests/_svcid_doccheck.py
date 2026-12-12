"""Operator doc check (ADR 0055, creds-4 redesign #2): every detection-py call in the docs goes through det-call.

The operator's only way to call detection-py is devtools/det-call METHOD PATH, which refuses any route off
ROUTE_ALLOWLIST["operator"] (it reads the committed inventory) and builds the curl command itself. This check reads
every line of every doc as text (prose, inline code, fenced and indented blocks alike: no markdown structure to slip
past, red-team V3/V9) and fails on:

  1. any HTTP client invocation - curl in any spelling (a full path, quotes or backslashes inside the word, `\\curl`),
     wget, httpie (`http`/`https` as a command), xh, curlie, aria2c, lynx, nc/ncat/netcat/socat/telnet,
     `openssl s_client`, `/dev/tcp/`, a python/node one-liner with an HTTP library - whose target is not ONE literal
     http(s) URL with a literal host and port that is not detection-py (127.0.0.1/localhost/[::1]:18000, the tunnel;
     detection.railway.internal), or that sends det.hdr / $DET_HDR;
  2. an indirect command that cannot be judged: a `$VAR`, `${VAR}`, `$(...)` or backtick in command position (R1:
     `$CURL ...`), `alias`, `eval`, `exec`, `xargs`, `env`/`command`/`builtin` in front of a client, `sh -c`/`bash -c`
     strings holding a client, a curl option that reads its target from elsewhere (-K/--config, --url, -: / --next);
  3. a detection marker (the tunnel port 18000, detection.railway.internal, det.hdr, DET_HDR) on a line that is not a
     det-call invocation and not one of the reviewed non-call lines in MARKER_LINES (the tunnel, the header file
     set-up, the URL tables);
  4. a det-call invocation whose method/path is not on the operator's allowlist (det-call would refuse it too).
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterable

DETCALL_RE = re.compile(r"(?:^|[\s`(;|&])(?:\./)?devtools/det-call\s+([A-Z]+)\s+(\"[^\"]*\"|'[^']*'|\S+)")
CLIENT_WORDS = ("curl", "wget", "httpie", "xh", "curlie", "aria2c", "lynx", "links", "w3m", "nc", "ncat", "netcat",
                "socat", "telnet")
DETECTION_HOSTS = re.compile(r"(?:127\.0\.0\.1|localhost|\[::1\]|0\.0\.0\.0)(?::18000)\b|:18000\b|"
                             r"detection\.railway\.internal")
MARKERS = re.compile(r"18000|detection\.railway\.internal|det\.hdr|DET_HDR")
# Reviewed lines that carry a detection marker but send nothing (exact text after whitespace normalisation).
MARKER_LINES = {
    "| orchestrator | detection | `http://detection.railway.internal:8000` |": "the private-network URL table",
    "| `DETECTION_SERVICE_URL` | yes | no | `http://detection.railway.internal:8000` (IaC) | → detection |":
        "the orchestrator variable table",
    "`ssh -N -L 127.0.0.1:18000:127.0.0.1:8000 <detection-service-instance-id>@ssh.railway.com`.":
        "opens the tunnel det-call uses; sends no request",
    "Put `Authorization: Bearer <ZBM_SERVICE_TOKEN>` in a file only you can read (`chmod 600`), e.g. `~/zbm/det.hdr`,":
        "where det-call reads the bearer from",
    "so the token is never on a command line. `devtools/det-call` (a checkout of this repository) reads it from there "
    "(`DET_HDR` overrides the path) and calls the tunnel at `http://127.0.0.1:18000`; it refuses any route that is not":
        "describes det-call",
    "`operator` instead of the bearer in `det.hdr`; the signing helper for these commands is not written yet.":
        "says signed mode is not implemented for the operator",
    "| `Authorization: Bearer <ZBM_SERVICE_TOKEN>` | Andre (operator, `devtools/det-call` over an SSH tunnel) | "
    "**forwarded** by hand | `docs/deploy/railway.md` \"connecting a real store\" steps 10-12 (`~/zbm/det.hdr`) |":
        "the inventory row for the operator credential",
}


def _norm(s: str) -> str:
    return " ".join(s.split())


def _dequote(s: str) -> str:
    """The word as a shell would read it after removing quotes and backslashes (c''url, cu\\rl, "curl")."""
    return re.sub(r"[\"'\\]", "", s)


def _template_match(template: str, path: str) -> bool:
    pat = "".join("[^/?#\\s]+" if part.startswith("{") else re.escape(part)
                  for part in re.split(r"(\{[^}]+\})", template))
    return re.fullmatch(pat, path) is not None


def detcall_route(method: str, path: str, operator: Iterable[tuple[str, str]]) -> tuple[str, str] | None:
    """The allowlisted (method, template) a det-call METHOD PATH is, or None."""
    p = path.strip("\"'").split("?", 1)[0]
    if ".." in p or "%" in p or "#" in p:
        return None
    for m, t in operator:
        if m == method and _template_match(t, p):
            return (m, t)
    return None


def _command_words(line: str) -> list[str]:
    """Words in command position: the first word of the line (after a list marker, a prompt, a backtick or `(`),
    and the first word after ; && || | $( ` ( then do else, skipping VAR=value prefixes."""
    toks = re.findall(r"\$\(|`|;|&&|\|\||\||\(|\)|[^\s;|&()`]+", line)
    out, start = [], True
    for t in toks:
        if t in (";", "&&", "||", "|", "$(", "`", "("):
            start = True
            continue
        if t == ")":
            continue
        if start:
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=\S*", t):
                continue  # an environment prefix: the command is the next word
            if t in ("-", "*", "+", "$", ">", "#") or re.fullmatch(r"\d+\.", t):
                continue  # a markdown list marker or a prompt
            out.append(t)
            start = t in ("then", "do", "else", "sudo", "time", "nohup", "!")
    return out


def _client_hits(line: str) -> list[str]:
    """Client program names used in the line, read after de-quoting (any spelling)."""
    dq = _dequote(line)
    hits = []
    for w in CLIENT_WORDS:
        if re.search(rf"(?:^|[\s`(;|&/=]){re.escape(w)}(?:$|[\s`);|&])", dq):
            hits.append(w)
    if re.search(r"(?:^|[\s`(;|&])https?\s+(?:-|GET\b|POST\b|PUT\b|PATCH\b|DELETE\b|HEAD\b|:|[\w.-]+:\d)", dq):
        hits.append("httpie")
    if re.search(r"openssl\s+s_client", dq):
        hits.append("openssl s_client")
    if "/dev/tcp/" in dq or "/dev/udp/" in dq:
        hits.append("/dev/tcp")
    if re.search(r"\b(?:python3?|node|perl|ruby)\b.*\b(?:urllib|requests|httpx|http\.client|fetch|socket|Net::HTTP|"
                 r"LWP)\b", dq):
        hits.append("scripted HTTP")
    return hits


def _judge_curl(argv: list[str]) -> str | None:
    """None when this curl argv names exactly one literal non-detection URL; else why not."""
    urls, i = [], 1
    while i < len(argv):
        a = argv[i]
        if a in ("-K", "--config", "--url", "-:", "--next", "--url-query") or a.startswith(("--config=", "--url=")):
            return f"curl {a} reads its target from elsewhere"
        if a in ("-H", "--header", "-d", "--data", "--data-raw", "--data-binary", "--json", "-X", "--request", "-o",
                 "--output", "-w", "--write-out", "-m", "--max-time", "--connect-timeout", "-F", "--form",
                 "--form-string", "--data-urlencode", "-u", "--user", "-A", "--user-agent", "-e", "--referer",
                 "--resolve", "--connect-to", "-x", "--proxy"):
            if a in ("--resolve", "--connect-to", "-x", "--proxy"):
                return f"curl {a} redirects the connection"
            i += 2
            continue
        if not a.startswith("-"):
            urls.append(a)
        i += 1
    if len(urls) != 1:
        return f"curl must name exactly one literal URL (found {len(urls)})"
    u = urls[0]
    m = re.fullmatch(r"https?://([^/\s?#]+)(\S*)", u)
    if m is None or "$" in u or "`" in u:
        return f"curl target {u!r} is not a literal http(s) URL"
    if DETECTION_HOSTS.search(m.group(1)):
        return f"curl to detection-py ({m.group(1)}) outside devtools/det-call"
    return None


def _segments(markdown: str) -> list[tuple[int, str]]:
    """(line number, text) units: every physical line, plus inline code spans joined across wrapped lines
    (a command split by the paragraph's line wrap), plus \\-continued lines joined."""
    lines = markdown.splitlines()
    out = [(i + 1, ln) for i, ln in enumerate(lines)]
    joined = re.sub(r"\\\n\s*", " ", markdown)
    for m in re.finditer(r"`([^`]+)`", joined, re.S):
        if "\n" in m.group(1) or "\\\n" in markdown[m.start():m.end()]:
            out.append((joined[:m.start()].count("\n") + 1, " ".join(m.group(1).split())))
    for i, ln in enumerate(joined.splitlines()):
        if ln not in lines:
            out.append((i + 1, ln))
    return out


def doc_problems(markdown: str, name: str, operator: Iterable[tuple[str, str]]) -> list[str]:
    operator = list(operator)
    probs: set[str] = set()
    for lineno, seg in _segments(markdown):
        norm = _norm(seg)
        where = f"{name}:{lineno}"
        detcalls = list(DETCALL_RE.finditer(seg))
        for m in detcalls:
            if detcall_route(m.group(1), m.group(2), operator) is None:
                probs.add(f"{where}: devtools/det-call {m.group(1)} {m.group(2)} is not on ROUTE_ALLOWLIST['operator']")
        cmds = _command_words(seg.replace("`", " ` "))
        for w in cmds:
            if w.startswith(("$", "${")) and len(cmds) > 0 and re.search(re.escape(w) + r"\s+\S", seg):
                probs.add(f"{where}: {w} in command position: an indirect command cannot be judged")
            if _dequote(w) in ("alias", "eval", "exec", "xargs", "source") and _client_hits(seg):
                probs.add(f"{where}: `{w}` in front of an HTTP client cannot be judged")
            if _dequote(w) in ("env", "command", "builtin") and _client_hits(seg):
                probs.add(f"{where}: `{w}` in front of an HTTP client hides it")
        hits = _client_hits(seg)
        if hits and re.search(r"\b(?:sh|bash|zsh|dash)\s+-c\b", seg) and MARKERS.search(seg):
            probs.add(f"{where}: a shell -c string sending to detection-py cannot be judged")
        if hits:
            if re.fullmatch(r"`?(?:curl|wget)`?", norm.strip(" .,:;()")) or not re.search(r"https?://|\$|-\w", seg):
                pass  # a mention ("`curl` lines"), not an invocation
            else:
                if any(h != "curl" for h in hits) and (MARKERS.search(seg) or "$" in seg):
                    probs.add(f"{where}: {hits} to detection-py or an unresolved target outside devtools/det-call")
                for m in re.finditer(r"(?:^|[\s`(;|&])([\"']?[\w/.\\\"']*c[\"'\\]*u[\"'\\]*r[\"'\\]*l[\"']?)(?=\s)",
                                     seg):
                    tail = seg[m.start(1):]
                    tail = re.split(r"`|\s(?:;|&&|\|\|?)\s|\)\s*$", tail)[0]
                    try:
                        argv = shlex.split(tail)
                    except ValueError:
                        argv = tail.split()
                    if not argv or not _dequote(argv[0]).endswith("curl"):
                        continue
                    why = _judge_curl(argv)
                    if why and (MARKERS.search(tail) or "$" in tail.split("://")[0] or "not a literal" in why
                                or "elsewhere" in why or "redirects" in why or "detection-py" in why):
                        probs.add(f"{where}: {why}")
                if ("det.hdr" in seg or "DET_HDR" in seg) and "curl" in _dequote(seg):
                    probs.add(f"{where}: sends det.hdr outside devtools/det-call")
        if MARKERS.search(seg) and norm not in MARKER_LINES:
            probs.add(f"{where}: detection marker outside devtools/det-call and the reviewed lines: {norm[:100]}")
    return sorted(probs)
