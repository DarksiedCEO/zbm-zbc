"""A page as a browser leaves it after its scripts have run.

Chrome runs in a network namespace of its own that has no way out: whatever a page tries (sockets, WebRTC, DNS, a hole
in Chrome), there is no network to reach. What the page needs is asked for through a pipe and answered here, one request
at a time, by the same door as every other request of Arachne: kill switches, robots.txt, address checks, the host's
turn, the crawl's budget. Only GET, only scripts and data: no form, no login, no download, no popup, no tracker, and the
page itself comes from the stored bytes, so rendering never asks for it again.

One browser per page, gone with its process namespace afterwards: nothing a page left behind meets the next one."""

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
REQUESTS_MAX = 80                  # sub-requests of one page
GONE_S = 20.0                      # for the killed processes to disappear
SETTLE_S = 0.6                     # quiet time after the last request before the page counts as finished
FETCHED_TYPES = ("Script", "XHR", "Fetch")
EMPTY_TYPES = {"Stylesheet": "text/css"}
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


@dataclass
class Rendered:
    html: bytes
    wants_to_go: str | None = None                     # where a script wanted to send the visitor
    blocked: dict = field(default_factory=dict)        # sub-requests not made, by reason
    requests: int = 0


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


class Renderer:
    """``fetch(url, headers, wait_s) -> Answer`` is the door, already bound to a crawl."""

    def __init__(self, chrome: str = CHROME, memory: int = 1536 * 1024 ** 2,
                 agent: str = "Mozilla/5.0 (compatible; ZBM-SEO-Audit/0.1)"):
        self.chrome, self.memory, self.agent = chrome, memory, agent
        self.one = threading.Lock()                    # one browser at a time, however many crawls want one
        if not (shutil.which(chrome) and shutil.which("unshare")):
            raise RendererUnavailable("Chrome or unshare is missing")
        test = subprocess.run([*_box(), "true"], capture_output=True, timeout=30)
        if test.returncode != 0:
            raise RendererUnavailable("no empty network namespace: " + test.stderr.decode(errors="replace")[:200])
        _sweep()

    def render(self, url: str, body: bytes, headers: dict, fetch: Callable[..., Answer], guard: Callable[[], None],
               max_bytes: int, deadline_s: float = 45.0) -> Rendered:
        with self.one:
            return self._render(url, body, headers, fetch, guard, max_bytes, deadline_s)

    def _render(self, url: str, body: bytes, headers: dict, fetch: Callable[..., Answer], guard: Callable[[], None],
                max_bytes: int, deadline_s: float) -> Rendered:
        profile = tempfile.mkdtemp(prefix=f"{PROFILE}{os.getpid()}-")
        if os.geteuid() == 0:
            os.chown(profile, int(NOBODY), int(NOBODY))
        fds: list[int] = []
        child = 0
        try:
            for end in (*os.pipe(), *os.pipe()):       # moved out of the way of 3 and 4, where Chrome expects its ends
                fds.append(fcntl.fcntl(end, fcntl.F_DUPFD_CLOEXEC, 10))
                os.close(end)
            to_chrome, into, out, from_chrome = fds
            child = self._start(profile, to_chrome, from_chrome)
            for end in (to_chrome, from_chrome):       # ours are closed, so that its death ends the pipe
                os.close(end)
                fds.remove(end)
            os.set_blocking(into, False)
            page = _Page(_Pipe(into, out), child, url, body, headers, fetch, guard, max_bytes, self.memory)
            return page.run(time.monotonic() + deadline_s)
        except OSError:
            raise RenderFailed("BROWSER_DIED") from None
        finally:
            if child:
                _end(child)
            for end in fds:
                os.close(end)
            shutil.rmtree(profile, ignore_errors=True)

    def _start(self, profile: str, to_chrome: int, from_chrome: int) -> int:
        command = [*_box(), self.chrome, f"--user-data-dir={profile}", f"--user-agent={self.agent}", *FLAGS]
        null = [(os.POSIX_SPAWN_OPEN, fd, "/dev/null", os.O_RDWR, 0) for fd in (0, 1, 2)]
        pipes = [(os.POSIX_SPAWN_DUP2, to_chrome, 3), (os.POSIX_SPAWN_DUP2, from_chrome, 4)]
        env = {"PATH": "/usr/bin:/bin", "HOME": profile, "TMPDIR": profile, "LANG": "C.UTF-8"}
        return os.posix_spawnp(command[0], command, env, file_actions=[*null, *pipes], setpgroup=0)


class _Page:
    def __init__(self, pipe: _Pipe, pid: int, url: str, body: bytes, headers: dict, fetch: Callable[..., Answer],
                 guard: Callable[[], None], max_bytes: int, memory: int):
        self.pipe, self.pid, self.url, self.body, self.headers = pipe, pid, url, body, headers
        self.fetch, self.guard, self.max_bytes, self.memory = fetch, guard, max_bytes, memory
        self.session = self.frame = ""
        self.given = self.loaded = self.navigating = False
        self.waiting: list[dict] = []
        self.quiet_since = 0.0
        self.end = 0.0
        self.next_look = 0.0
        self.out = Rendered(b"")
        self.blocked: Counter[str] = Counter()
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
        if method == "Fetch.requestPaused":
            self.waiting.append(p)
        elif method == "Page.loadEventFired" or (method == "Page.frameStoppedLoading" and self.given
                                                 and p["frameId"] == self.frame):
            # the second alone comes when a script wanted to leave the page: its load event is then never sent
            self.loaded, self.quiet_since = True, time.monotonic()
        elif method == "Page.javascriptDialogOpening":
            self.pipe.send("Page.handleJavaScriptDialog", {"accept": False}, session)
        elif method == "Target.targetCreated" and self.navigating and p["targetInfo"]["type"] == "page":
            self.blocked["popup"] += 1
            self.pipe.send("Target.closeTarget", {"targetId": p["targetInfo"]["targetId"]})
        elif method in ("Inspector.targetCrashed", "Target.targetCrashed"):
            raise RenderFailed("PAGE_CRASHED")

    # ----------------------------------------------------------------------------------------------------- run

    def run(self, end: float) -> Rendered:
        self.end = end
        self.ask("Browser.setDownloadBehavior", {"behavior": "deny"})
        self.ask("Target.setDiscoverTargets", {"discover": True})
        target = self.ask("Target.createTarget", {"url": "about:blank"})["targetId"]
        self.session = self.ask("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        for method, params in (("Page.enable", {}), ("Network.enable", {}),
                               ("Network.setBypassServiceWorker", {"bypass": True}),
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
        self.out.blocked = dict(self.blocked)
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
        request, kind, number = paused["request"], paused.get("resourceType"), paused["requestId"]
        why = self.refusal(paused, request, kind)
        if why == "the page":
            self.given = True
            kept = {k: v for k, v in self.headers.items() if k == "content-type"}
            return self.fulfil(number, 200, kept or {"content-type": "text/html"}, self.body)
        if why == "empty":
            return self.fulfil(number, 200, {"content-type": EMPTY_TYPES[kind]}, b"")
        if why is None:
            got = self.get(request, kind)
            if got.state == "OK" and got.redirect_to is None:
                return self.fulfil(number, got.status, got.headers, got.body or b"")
            if got.state == "OK":                      # Chrome asks for the target itself; it is judged like any other
                return self.fulfil(number, got.status, {**got.headers, "location": got.redirect_to}, b"")
            why = got.state.lower()
        self.blocked[why] += 1
        if why in ("navigation", "frame"):             # "no content" leaves the page standing, an error would not
            return self.fulfil(number, 204, {}, b"")
        self.pipe.send("Fetch.failRequest", {"requestId": number, "errorReason": "BlockedByClient"}, self.session)
        return None

    def refusal(self, paused: dict, request: dict, kind: str | None) -> str | None:
        """None: may be asked for. "the page": the stored bytes. Otherwise why not."""
        if kind == "Document":
            if paused.get("frameId") != self.frame:
                return "frame"
            if not self.given and request["method"] == "GET":
                return "the page"
            if request["method"] == "GET" and self.out.wants_to_go is None:
                self.out.wants_to_go = request["url"][:2048]
            return "navigation"
        if request["method"] != "GET":
            return "method"
        if kind in EMPTY_TYPES:
            return "empty"
        if kind not in FETCHED_TYPES:
            return "type"
        if "event-stream" in {k.lower(): v for k, v in request["headers"].items()}.get("accept", ""):
            return "stream"                            # it would never end
        try:
            host = urls.parse(request["url"]).host
        except urls.BadUrl:
            return "address"
        if any(host == t or host.endswith("." + t) for t in TRACKERS):
            return "tracker"
        return "too many" if self.out.requests >= REQUESTS_MAX else None

    def get(self, request: dict, kind: str) -> Answer:
        """The door may first have to read robots.txt, or to wait for the host's turn: that time is the page's."""
        extra = {} if request["url"].startswith(self.origin + "/") else {"Origin": self.origin}
        while True:
            self.guard()
            left = self.end - time.monotonic()
            if left <= 0:
                raise RenderFailed("TIMEOUT")
            got = self.fetch(urls.parse(request["url"]), extra, kind == "Script", left)
            if got.state == "KILLED":
                raise Killed(got.headers.get("switch", "ALL"))
            if got.state != "WAIT":
                self.out.requests += 1
                return got
            time.sleep(min(max(got.wait, 0.01), 0.25, left))

    def fulfil(self, number: str, status: int, headers: dict, body: bytes) -> None:
        listed = [{"name": k, "value": v} for k, v in headers.items()
                  if k in ("content-type", "location") or k.startswith("access-control-")]
        self.pipe.send("Fetch.fulfillRequest", {"requestId": number, "responseCode": status, "responseHeaders": listed,
                                                "body": base64.b64encode(body).decode()}, self.session)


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
