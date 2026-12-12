"""Operator doc check (ADR 0055, creds-4 redesign #2): every detection-py call in the docs goes through det-call.

The operator's only way to call detection-py is devtools/det-call METHOD PATH, which refuses any route off
ROUTE_ALLOWLIST["operator"] (it reads the committed inventory) and builds the curl command itself. This check reads
every line of every doc as text (prose, inline code, fenced and indented blocks alike, plus inline code spans joined
across their line wrap: no markdown structure to slip past, red-team V3/V9) and fails on:

  1. detection-py's address or credential - the tunnel port 18000, det.hdr, DET_HDR, and detection.railway.internal
     on a line that also runs an HTTP client - searched in the text and in the text with quotes and backslashes
     removed (180""00), on any line that is not one of the reviewed non-call lines in MARKER_LINES (R1, R2, V3, V6,
     V8, V9 all carry one);
  2. a variable or command substitution in command position (`$CURL -X ...`, `$(which curl) ...`) on a line with a
     URL, an HTTP client or a marker: what runs cannot be judged;
  3. a URL host built from a variable joined to other text or from a substitution (`http://${H}00/`), on a line that
     runs an HTTP client;
  4. curl options that take the target or the connection from elsewhere (-K/--config, --resolve, --connect-to,
     --proxy/-x, --url, --next);
  5. a det-call invocation whose method/path is not on the operator's allowlist (det-call would refuse it too).
A det-call line never carries a marker: det-call itself knows the tunnel and the header file.
"""

from __future__ import annotations

import re
from pathlib import Path
from collections.abc import Iterable

DETCALL_RE = re.compile(r"(?:^|[\s`(;|&])(?:\./)?devtools/det-call\s+([A-Za-z]+)\s+(\"[^\"]*\"|'[^']*'|[^\s`]+)")
MARKERS = re.compile(r"18000|det\.hdr|DET_HDR")
# detection-py's private host is a marker on a line that also runs an HTTP client (URL tables name it).
PRIVATE_HOST = re.compile(r"detection\.railway\.internal")
# A tunnel to detection (DOC1, round 4: a second local port forwarded to detection's :8000 outside the reviewed line).
TUNNEL = re.compile(r"-L\s+(?:(?:127\.0\.0\.1|localhost|\[::1\]):)?(\d{2,5}):[^:\s`]+:8000\b")
DETECTION_INSTANCE = re.compile(r"detection-service-instance")
LOCAL_PORT = re.compile(r"(?:127\.0\.0\.1|localhost|\[::1\]|0\.0\.0\.0):(\d{2,5})\b")
CLIENT_ANY = re.compile(r"curl|wget|https?\s|httpie|\bxh\b|aria2c|\bnc\b|ncat|netcat|socat|telnet|/dev/tcp|urllib|"
                        r"requests|httpx|s_client", re.I)
# Reviewed lines that carry a detection marker but send nothing (exact text after whitespace normalisation).
MARKER_LINES = {
    "`ssh -N -L 127.0.0.1:18000:127.0.0.1:8000 <detection-service-instance-id>@ssh.railway.com`.":
        "docs/deploy/railway.md step 10: opens the tunnel det-call sends through; sends no request",
    "Put `Authorization: Bearer <ZBM_SERVICE_TOKEN>` in a file only you can read (`chmod 600`), e.g. `~/zbm/det.hdr`,":
        "docs/deploy/railway.md step 10: where det-call reads the bearer from",
    "| `Authorization: Bearer <ZBM_SERVICE_TOKEN>` | Andre (operator, `devtools/det-call` over an SSH tunnel) | "
    "**forwarded** by hand | `docs/deploy/railway.md` \"connecting a real store\" steps 10-12 (`~/zbm/det.hdr`) |":
        "docs/security/service-identity-inventory.md: the inventory row for the operator credential",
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


# A command whose program is a variable or a command substitution, followed by an option, a URL or an @file: what
# runs cannot be judged (red-team R1 `$CURL ...`, `$(which curl) ...`). Shell variables only ($13.00 is money).
INDIRECT = re.compile(r"(?:^|[;&(]|^\s*(?:[-*+>]|\d+\.)\s|`)\s*(?:[A-Za-z_]\w*=\S*\s+)*"
                      r"(\$\{?[A-Za-z_]\w*\}?|\$\([^)]*\))\s+(?:-|\S*://|@)")
# curl options that take the target or the connection from somewhere this check cannot read.
CURL_REDIRECT = re.compile(r"curl\b[^`\n]*\s(?:-K|--config|--resolve|--connect-to|--proxy|-x|--url|-:|--next|"
                           r"--config=\S+|--url=\S+)(?:\s|=|$)")
URL_HOST = re.compile(r"https?://([^/\s'\"`?#]+)")


def _joined_host(seg: str) -> bool:
    """A URL host built from a variable joined to other text (${H}00, $H:18000) or from a command substitution."""
    for m in URL_HOST.finditer(seg):
        host = m.group(1)
        if "$(" in host:
            return True
        if "$" in host and not re.fullmatch(r"\$\{?[A-Za-z_]\w*\}?", host):
            return True
    return False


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
    tunnels = set(TUNNEL.findall(markdown)) | {"18000"}
    for lineno, seg in _segments(markdown):
        norm = _norm(seg)
        where = f"{name}:{lineno}"
        for m in DETCALL_RE.finditer(seg):
            if detcall_route(m.group(1), m.group(2), operator) is None:
                probs.add(f"{where}: devtools/det-call {m.group(1)} {m.group(2)} is not on ROUTE_ALLOWLIST['operator']")
        dq = _dequote(seg)
        client = CLIENT_ANY.search(dq) is not None
        marked = MARKERS.search(seg) or MARKERS.search(dq) or (client and PRIVATE_HOST.search(dq))
        if CURL_REDIRECT.search(dq):
            probs.add(f"{where}: a curl option that takes the target or the connection from elsewhere")
        if INDIRECT.search(seg) and (client or marked or "://" in seg):
            probs.add(f"{where}: a variable or substitution in command position: what runs cannot be judged")
        if _joined_host(seg) and client:
            probs.add(f"{where}: a URL host built from a variable joined to text or from a substitution")
        # Markers are searched in the de-quoted text too (180""00, det''.hdr); a reviewed line must match whole.
        # A port this doc forwards to detection's :8000 is detection, whatever its number (DOC1).
        if client and any(p in tunnels for p in LOCAL_PORT.findall(dq)):
            marked = True
        if (TUNNEL.search(dq) or DETECTION_INSTANCE.search(dq)) and norm not in MARKER_LINES:
            marked = True
        if marked and norm not in MARKER_LINES:
            probs.add(f"{where}: detection-py's address or credential outside devtools/det-call and the reviewed "
                      f"lines: {norm[:100]}")
    return sorted(probs)


_LINKED = re.compile(r"(?:`|\]\()((?:\.{0,2}/)?[\w./-]+\.md)(?:`|\)|#)")


def docs_to_scan(root: Path) -> list[Path]:
    """Every markdown file under docs/ and devtools/, and every repository markdown file one of them links to (a
    backticked path or a [text](path) link, resolved against the repository root or the linking file), transitively
    (DOC2, round 4: a runbook outside docs/ linked from the runbook)."""
    root = root.resolve()
    todo = [p for d in ("docs", "devtools") if (root / d).is_dir() for p in sorted((root / d).rglob("*.md"))]
    seen: set[Path] = set()
    while todo:
        p = todo.pop().resolve()
        if p in seen or not p.is_file():
            continue
        seen.add(p)
        for m in _LINKED.finditer(p.read_text(encoding="utf-8", errors="replace")):
            for cand in (root / m.group(1), p.parent / m.group(1)):
                cand = cand.resolve()
                if cand.is_file() and root in cand.parents and cand not in seen:
                    todo.append(cand)
    return sorted(seen)
