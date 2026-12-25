"""A page as a browser leaves it after its scripts have run.

Chrome runs in a network namespace of its own that has no way out: whatever a page tries (sockets, WebRTC, DNS, a hole
in Chrome), there is no network to reach. What the page needs is asked for through a pipe and answered here, one request
at a time, by the same door as every other request of Arachne: kill switches, robots.txt, address checks, the host's
turn, the crawl's budget. Only GET: no form, no login, no download, no popup, and the page itself comes from the stored
bytes, so rendering never asks for it again.

A page is a stranger's program, and must not make us its messenger. ``Reach`` says what it may ask for: scripts from the
site, from hosts that the HTML the server sent names as the source of a script, and from hosts an operator listed; data
from the site and from hosts listed for data. Pictures, fonts and films are never loaded, style sheets are answered
empty: we read nothing in them.
A redirect is judged by its target. All else is refused and noted.

Each page gets a browser context of its own, empty and thrown away afterwards: no cookie, storage or cache of one page
meets the next. The Chrome process serves one crawl (so one client and one site) and is replaced after every failure
and after ``PAGES_MAX`` pages. What that gives up against a browser per page: a page that breaks out of Chrome's page
process into its main one could falsify the later pages of the same crawl. ``isolation="page"`` starts a new one each
time."""

from __future__ import annotations

import base64
import contextlib
import fcntl
import json
import os
import select
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from arachne import urls
from arachne.outbound import Answer
from primitives import Killed

CHROME = "/usr/bin/google-chrome"
NOBODY = "65534"
PROFILE = "arachne-chrome-"
MESSAGE_MAX = 64 * 1024 ** 2
PAGES_MAX = 50                     # pages one Chrome process renders
BROWSERS_MAX = 2                   # Chrome processes kept waiting, each for its own crawl
REQUESTS_MAX = 80                  # sub-requests of one page
FOREIGN_MAX = 20                   # of these, to hosts that are not the site
FOREIGN_LENGTH = 300               # characters of path and query in an address on such a host
NOTES_MAX = 100                    # different refusals written down for one page; the rest is counted
GONE_S = 20.0                      # for the killed processes to disappear
SETTLE_S = 0.6                     # quiet time after the last request before the page counts as finished
CONTENT = ("script", "data", "eventsource", "websocket", "worker", "preflight", "other")      # can bring words
KINDS = {"xhr": "data", "fetch": "data"}                # Chrome does not tell the two apart reliably
TRACKERS = ("google-analytics.com", "googletagmanager.com", "doubleclick.net", "googlesyndication.com",
            "connect.facebook.net", "facebook.com", "hotjar.com", "clarity.ms", "segment.io", "segment.com",
            "mixpanel.com", "analytics.tiktok.com", "bat.bing.com", "snap.licdn.com", "sc-static.net", "criteo.com")
FLAGS = ("--headless=new", "--remote-debugging-pipe", "--no-first-run", "--no-default-browser-check",
         "--disable-extensions",
         "--disable-background-networking", "--disable-sync", "--disable-component-update", "--disable-default-apps",
         "--disable-gpu", "--disable-breakpad", "--disable-crash-reporter", "--disable-dev-shm-usage", "--mute-audio",
         "--disable-client-side-phishing-detection", "--hide-scrollbars",
         "--disable-features=Translate,MediaRouter,OptimizationHints,Prerender2", "--disable-quic",
         "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--proxy-server=http://127.0.0.1:9",
         "--proxy-bypass-list=<-loopback>", "--js-flags=--max-old-space-size=512", "--password-store=basic",
         "--disable-site-isolation-trials", "about:blank")


class RenderFailed(RuntimeError):
    """No rendered page: the reason is the message."""


class RendererUnavailable(RuntimeError):
    """This machine cannot give Chrome a namespace without a network, so no page is rendered on it."""


@dataclass(frozen=True)
class Reach:
    """Where a page's scripts may load from. ``scripts``: hosts the server's own HTML names as the source of a script;
    ``data`` and ``listed``: hosts the operator listed, for fetch and XHR and for scripts; ``foreign``: requests to any
    of them that the crawl has left."""

    site: tuple[str, ...]
    scripts: frozenset[str] = frozenset()
    data: frozenset[str] = frozenset()
    listed: frozenset[str] = frozenset()
    foreign: int = 0


@dataclass
class Rendered:
    html: bytes
    wants_to_go: str | None = None                     # where a script wanted to send the visitor
    refused: Counter = field(default_factory=Counter)  # (host, kind, reason) -> how often
    refused_total: int = 0
    content_missing: bool = False                      # something refused or failed could have brought content
    requests: int = 0
    foreign: int = 0

    def note(self) -> dict:
        return {"refused": [{"host": h, "kind": k, "reason": r, "count": n} for (h, k, r), n in
                            sorted(self.refused.items())],
                "refused_total": self.refused_total, "content_may_be_missing": self.content_missing, "basis": "PAGE"}


class _Pipe:
    """Chrome's debugging pipe: JSON messages, each ended by a zero byte."""

    def __init__(self, into: int, out: int):
        self.into, self.out, self.buffer, self.last = into, out, bytearray(), 0

    def send(self, method: str, params: dict | None = None, session: str | None = None) -> int:
        self.last += 1
        message = {"id": self.last, "method": method, "params": params or {}}
        if session:
            message["sessionId"] = session
        data = memoryview(json.dumps(message).encode() + b"\0")
        while data:
            _, ready, _ = select.select([], [self.into], [], 10)
            if not ready:
                raise RenderFailed("BROWSER_STUCK")
            data = data[os.write(self.into, data[:65536]):]
        return self.last

    def read(self, wait: float) -> dict | None:
        end = time.monotonic() + wait
        while (cut := self.buffer.find(b"\0")) < 0:
            ready, _, _ = select.select([self.out], [], [], max(0.0, end - time.monotonic()))
            if not ready:
                return None
            chunk = os.read(self.out, 1 << 20)
            if not chunk:
                raise RenderFailed("BROWSER_DIED")
            self.buffer += chunk
            if len(self.buffer) > MESSAGE_MAX:
                raise RenderFailed("TOO_LARGE")
        message = json.loads(self.buffer[:cut])
        del self.buffer[:cut + 1]
        return message


def _box() -> list[str]:
    """Empty network and process namespaces; an ordinary user inside when we are root, so that Chrome's own sandbox
    stays on. Killing the first process takes every descendant with it."""
    if os.geteuid() == 0:
        return ["unshare", "--net", "--pid", "--fork", "--mount-proc", "--kill-child", "setpriv", f"--reuid={NOBODY}",
                f"--regid={NOBODY}", "--clear-groups"]
    return ["unshare", "--map-current-user", "--net", "--pid", "--fork", "--mount-proc", "--kill-child"]


class _Browser:
    """One Chrome process in its namespace, and the pipe to it."""

    def __init__(self, chrome: str, agent: str):
        self.profile = tempfile.mkdtemp(prefix=f"{PROFILE}{os.getpid()}-")
        self.fds: list[int] = []
        self.pid = self.pages = 0
        self.ready = False
        try:
            if os.geteuid() == 0:
                os.chown(self.profile, int(NOBODY), int(NOBODY))
            for end in (*os.pipe(), *os.pipe()):       # moved out of the way of 3 and 4, where Chrome expects its ends
                self.fds.append(fcntl.fcntl(end, fcntl.F_DUPFD_CLOEXEC, 10))
                os.close(end)
            to_chrome, into, out, from_chrome = self.fds
            self.pid = self._start(chrome, agent, to_chrome, from_chrome)
            for end in (to_chrome, from_chrome):       # ours are closed, so that its death ends the pipe
                os.close(end)
                self.fds.remove(end)
            os.set_blocking(into, False)
            self.pipe = _Pipe(into, out)
        except BaseException:
            self.end()
            raise

    def _start(self, chrome: str, agent: str, to_chrome: int, from_chrome: int) -> int:
        command = [*_box(), chrome, f"--user-data-dir={self.profile}", f"--user-agent={agent}", *FLAGS]
        null = [(os.POSIX_SPAWN_OPEN, fd, "/dev/null", os.O_RDWR, 0) for fd in (0, 1, 2)]
        pipes = [(os.POSIX_SPAWN_DUP2, to_chrome, 3), (os.POSIX_SPAWN_DUP2, from_chrome, 4)]
        env = {"PATH": "/usr/bin:/bin", "HOME": self.profile, "TMPDIR": self.profile, "LANG": "C.UTF-8"}
        return os.posix_spawnp(command[0], command, env, file_actions=[*null, *pipes], setpgroup=0)

    def end(self) -> None:
        if self.pid:
            _end(self.pid)
            self.pid = 0
        while self.fds:
            os.close(self.fds.pop())
        shutil.rmtree(self.profile, ignore_errors=True)


class Renderer:
    """``fetch(url, headers, script, wait_s) -> Answer`` is the door, already bound to a crawl. ``owner`` names that
    crawl: a Chrome process never serves two of them. One page is rendered at a time."""

    def __init__(self, chrome: str = CHROME, memory: int = 1536 * 1024 ** 2,
                 agent: str = "Mozilla/5.0 (compatible; ZBM-SEO-Audit/0.1)"):
        self.chrome, self.memory, self.agent = chrome, memory, agent
        self.one = threading.Lock()
        self.browsers: dict[str, _Browser] = {}        # owner -> its Chrome, the one used last at the end
        self.started = 0
        if not (shutil.which(chrome) and shutil.which("unshare")):
            raise RendererUnavailable("Chrome or unshare is missing")
        test = subprocess.run([*_box(), "true"], capture_output=True, timeout=30)
        if test.returncode != 0:
            raise RendererUnavailable("no empty network namespace: " + test.stderr.decode(errors="replace")[:200])
        _sweep()

    def render(self, url: str, body: bytes, headers: dict, fetch: Callable[..., Answer], guard: Callable[[], None],
               max_bytes: int, deadline_s: float = 45.0, reach: Reach | None = None, owner: str = "",
               isolation: str = "crawl") -> Rendered:
        with self.one:
            guard()
            end = time.monotonic() + deadline_s
            browser, whole = self._browser(owner), False
            try:
                page = _Page(browser, url, body, headers, fetch, guard, max_bytes, self.memory,
                             reach or Reach((urls.parse(url).host,)))
                out = page.run(end)
                whole = True
                return out
            except OSError:
                raise RenderFailed("BROWSER_DIED") from None
            finally:                                   # after anything out of the ordinary nobody uses it again
                browser.pages += 1
                if not whole or isolation == "page" or browser.pages >= PAGES_MAX:
                    self._leave(owner)

    def _browser(self, owner: str) -> _Browser:
        browser = self.browsers.pop(owner, None)
        while browser is None and len(self.browsers) >= BROWSERS_MAX:
            self._leave(next(iter(self.browsers)))
        if browser is None:
            try:
                browser = _Browser(self.chrome, self.agent)
            except OSError:
                raise RenderFailed("BROWSER_DIED") from None
            self.started += 1
        self.browsers[owner] = browser
        return browser

    def _leave(self, owner: str) -> None:
        if (browser := self.browsers.pop(owner, None)) is not None:
            browser.end()

    def leave(self, owner: str) -> None:
        """This crawl is over."""
        with self.one:
            self._leave(owner)

    def close(self) -> None:
        with self.one:
            for owner in list(self.browsers):
                self._leave(owner)


class _Page:
    def __init__(self, browser: _Browser, url: str, body: bytes, headers: dict, fetch: Callable[..., Answer],
                 guard: Callable[[], None], max_bytes: int, memory: int, reach: Reach):
        self.browser, self.pipe, self.pid = browser, browser.pipe, browser.pid
        self.url, self.body, self.headers = url, body, headers
        self.fetch, self.guard, self.max_bytes, self.memory = fetch, guard, max_bytes, memory
        self.reach = reach
        self.session = self.frame = ""
        self.given = self.loaded = self.navigating = False
        self.waiting: list[dict] = []
        self.quiet_since = 0.0
        self.end = 0.0
        self.next_look = 0.0
        self.out = Rendered(b"")
        self.origin = url[:url.index("/", 8)]

    # -------------------------------------------------------------------------------------------------- talking

    def ask(self, method: str, params: dict | None = None, session: str | None = None) -> dict:
        """One command and its answer; what Chrome says in between is handled or kept."""
        number = self.pipe.send(method, params, session)
        while True:
            message = self.next(0.25)
            if message is None:
                continue
            if message.get("id") == number:
                if "error" in message:
                    raise RenderFailed(f"BROWSER_REFUSED {method}")
                return message["result"]
            self.hear(message)

    def next(self, wait: float) -> dict | None:
        """The next message. Every wait ends here: at the deadline, on a kill switch, over the memory limit."""
        now = time.monotonic()
        if now >= self.end:
            raise RenderFailed("TIMEOUT")
        if now >= self.next_look:
            self.guard()
            if sum(_below(self.pid).values()) > self.memory:
                raise RenderFailed("MEMORY")
            self.next_look = now + 0.25
        return self.pipe.read(min(wait, self.end - now))

    def hear(self, message: dict) -> None:
        method, p, session = message.get("method"), message.get("params", {}), message.get("sessionId")
        if session is not None and session != self.session and method != "Page.javascriptDialogOpening":
            return                                     # a page before this one, still being taken down
        if method == "Fetch.requestPaused":
            self.waiting.append(p)
        elif method == "Page.loadEventFired" or (method == "Page.frameStoppedLoading" and self.given
                                                 and p["frameId"] == self.frame):
            # the second alone comes when a script wanted to leave the page: its load event is then never sent
            self.loaded, self.quiet_since = True, time.monotonic()
        elif method == "Page.javascriptDialogOpening":
            self.pipe.send("Page.handleJavaScriptDialog", {"accept": False}, session)
        elif method == "Target.targetCreated" and self.navigating and p["targetInfo"]["type"] == "page":
            self.refuse(p["targetInfo"].get("url", ""), "popup", "not_loaded")
            self.pipe.send("Target.closeTarget", {"targetId": p["targetInfo"]["targetId"]})
        elif method == "Network.webSocketCreated":     # it finds no network; that it was tried is what counts
            self.refuse(p["url"], "websocket", "not_loaded")
        elif method == "Target.attachedToTarget" and "worker" in p["targetInfo"]["type"] and self.navigating:
            self.refuse(self.url, "worker", "not_loaded")          # its own requests reach nobody
        elif method in ("Inspector.targetCrashed", "Target.targetCrashed"):
            raise RenderFailed("PAGE_CRASHED")

    # ----------------------------------------------------------------------------------------------------- run

    def run(self, end: float) -> Rendered:
        self.end = end
        if not self.browser.ready:
            self.ask("Target.setDiscoverTargets", {"discover": True})
            self.browser.ready = True
        context = self.ask("Target.createBrowserContext", {"disposeOnDetach": True})["browserContextId"]
        self.ask("Browser.setDownloadBehavior", {"behavior": "deny", "browserContextId": context})
        target = self.ask("Target.createTarget", {"url": "about:blank", "browserContextId": context})["targetId"]
        self.session = self.ask("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        for method, params in (("Page.enable", {}), ("Network.enable", {}),
                               ("Network.setBypassServiceWorker", {"bypass": True}),
                               ("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": False,
                                                         "flatten": True}),
                               ("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})):
            self.ask(method, params, self.session)
        self.frame = self.ask("Page.getFrameTree", {}, self.session)["frameTree"]["frame"]["id"]
        self.navigating = True
        self.pipe.send("Page.navigate", {"url": self.url}, self.session)
        while not (self.loaded and time.monotonic() - self.quiet_since >= SETTLE_S and not self.waiting):
            if self.waiting:
                self.answer(self.waiting.pop(0))
                self.quiet_since = time.monotonic()
            elif (message := self.next(0.1)) is not None:
                self.hear(message)
        self.out.html = self.snapshot()
        self.navigating = False
        self.ask("Target.disposeBrowserContext", {"browserContextId": context})
        return self.out

    def snapshot(self) -> bytes:
        """Read in a world of our own: the page's scripts cannot change what outerHTML means there."""
        world = self.ask("Page.createIsolatedWorld", {"frameId": self.frame}, self.session)["executionContextId"]
        code = f"(()=>{{const h=document.documentElement.outerHTML;return h.length>{self.max_bytes}?null:h}})()"
        ask = {"expression": code, "contextId": world, "returnByValue": True}
        got = self.ask("Runtime.evaluate", ask, self.session)
        html = got.get("result", {}).get("value")
        if not isinstance(html, str):
            raise RenderFailed("TOO_LARGE")
        return ("<!DOCTYPE html>" + html).encode("utf-8", errors="replace")

    # ------------------------------------------------------------------------------------------------ requests

    def answer(self, paused: dict) -> None:
        request, number = paused["request"], paused["requestId"]
        kind = (paused.get("resourceType") or "Other").lower()
        kind = KINDS.get(kind, kind)
        if kind == "other" and request["url"] == self.origin + "/favicon.ico":
            return self.fulfil(number, 204, {}, b"")   # Chrome's own wish, not the page's
        why = self.refusal(paused, request, kind)
        if why == "the page":
            self.given = True
            kept = {k: v for k, v in self.headers.items() if k == "content-type"}
            return self.fulfil(number, 200, kept or {"content-type": "text/html"}, self.body)
        if why == "empty":
            return self.fulfil(number, 200, {"content-type": "text/css"}, b"")
        if why is None:
            got = self.get(request, kind)
            if got.state == "OK":
                if (short := _short_of(got, kind)) is not None:
                    self.refuse(request["url"], kind, short)
                target = {} if got.redirect_to is None else {"location": got.redirect_to}
                return self.fulfil(number, got.status, {**got.headers, **target}, got.body or b"")
            why = got.state.lower()
        self.refuse(request["url"], kind, why)
        if kind == "document":                         # "no content" leaves the page standing, an error would not
            return self.fulfil(number, 204, {}, b"")
        self.pipe.send("Fetch.failRequest", {"requestId": number, "errorReason": "BlockedByClient"}, self.session)
        return None

    def refuse(self, url: str, kind: str, why: str) -> None:
        try:
            host = urls.parse(url.replace("ws", "http", 1) if kind == "websocket" else url).host
        except urls.BadUrl:
            host = "?"
        self.out.refused_total += 1
        note = (host, kind, why)
        if note in self.out.refused or len(self.out.refused) < NOTES_MAX:
            self.out.refused[note] += 1
        measured = why == "tracker" and not _is(host, ("googletagmanager.com",))       # that one can bring content
        self.out.content_missing = self.out.content_missing or (kind in CONTENT and not measured)

    def refusal(self, paused: dict, request: dict, kind: str) -> str | None:
        """None: may be asked for. "the page": the stored bytes. "empty": answered here. Otherwise why not."""
        if kind == "document":
            if paused.get("frameId") != self.frame:
                return "frame"
            if not self.given and request["method"] == "GET":
                return "the page"
            if request["method"] == "GET" and self.out.wants_to_go is None:
                self.out.wants_to_go = request["url"][:2048]
            return "navigation"
        if request["method"] != "GET":
            return "method"
        if kind == "stylesheet":
            return "empty"
        if kind not in ("script", "data") or "event-stream" in {
                k.lower(): v for k, v in request["headers"].items()}.get("accept", ""):
            return "not_loaded"
        try:
            url = urls.parse(request["url"])
        except urls.BadUrl:
            return "address"
        listed = kind == "script" and url.host in self.reach.listed
        if _is(url.host, TRACKERS) and not listed:     # a list the operator wrote goes before ours
            return "tracker"
        if self.out.requests >= REQUESTS_MAX:
            return "too_many"
        if urls.in_scope(url, list(self.reach.site)):
            return None
        if not listed and url.host not in (self.reach.scripts if kind == "script" else self.reach.data):
            return "host"
        if len(url.url) - url.url.index("/", 8) > FOREIGN_LENGTH:
            return "address_too_long"
        return "too_many" if self.out.foreign >= min(FOREIGN_MAX, self.reach.foreign) else None

    def get(self, request: dict, kind: str) -> Answer:
        """The door may first have to read robots.txt, or to wait for the host's turn: that time is the page's."""
        url, extra = urls.parse(request["url"]), {} if request["url"].startswith(self.origin + "/") else {
            "Origin": self.origin}
        while True:
            self.guard()
            left = self.end - time.monotonic()
            if left <= 0:
                raise RenderFailed("TIMEOUT")
            got = self.fetch(url, extra, kind == "script", left)
            if got.state == "KILLED":
                raise Killed(got.headers.get("switch", "ALL"))
            if got.state != "WAIT":
                self.out.requests += 1
                self.out.foreign += not urls.in_scope(url, list(self.reach.site))
                return got
            time.sleep(min(max(got.wait, 0.01), 0.25, left))

    def fulfil(self, number: str, status: int, headers: dict, body: bytes) -> None:
        listed = [{"name": k, "value": v} for k, v in headers.items()
                  if k in ("content-type", "location") or k.startswith("access-control-")]
        self.pipe.send("Fetch.fulfillRequest", {"requestId": number, "responseCode": status, "responseHeaders": listed,
                                                "body": base64.b64encode(body).decode()}, self.session)


def _short_of(got: Answer, kind: str) -> str | None:
    """Why this answer may not be what another visitor gets: then nobody can say from it what the page lacks. "Not
    found" (404, 410) is everybody's answer. A script that comes as a web page is a wall or an error page."""
    if got.status >= 400 and got.status not in (404, 410):
        return f"status_{got.status}"
    if kind == "script" and got.status < 300 and got.headers.get("content-type", "").lower().startswith(
            ("text/html", "application/xhtml")):
        return "not_a_script"
    return None


def _is(host: str, names: tuple[str, ...]) -> bool:
    return any(host == n or host.endswith("." + n) for n in names)


def _sweep() -> None:
    """Removes the profiles of our own crawlers that were killed. The name holds the process that made it."""
    for folder in Path(tempfile.gettempdir()).glob(PROFILE + "*-*"):
        maker = folder.name.removeprefix(PROFILE).partition("-")[0]
        if maker.isdecimal() and not Path(f"/proc/{maker}").exists():
            shutil.rmtree(folder, ignore_errors=True)


def _below(leader: int) -> dict[int, int]:
    """Every process started by ``leader``, itself included, with its resident bytes (Linux)."""
    children: dict[int, list[int]] = {}
    size: dict[int, int] = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdecimal():
            with contextlib.suppress(OSError, ValueError, IndexError):
                parts = (entry / "stat").read_text().rpartition(")")[2].split()
                children.setdefault(int(parts[1]), []).append(int(entry.name))
                size[int(entry.name)] = int(parts[21]) * os.sysconf("SC_PAGE_SIZE")
    found, todo = {}, [leader]
    while todo:
        pid = todo.pop()
        found[pid] = size.get(pid, 0)
        todo += children.get(pid, [])
    return found


def _end(leader: int) -> None:
    """Kills the namespace and waits until every process that was in it is gone, not only the first."""
    family = _below(leader)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(leader, signal.SIGKILL)
    os.waitpid(leader, 0)
    end = time.monotonic() + GONE_S
    while any(Path(f"/proc/{pid}").exists() for pid in family) and time.monotonic() < end:
        time.sleep(0.02)
