# The container Arachne has to run in

Arachne runs strangers' programs: the scripts of the pages it renders. Chrome keeps them apart from the machine, and
they have no network. If Chrome itself has a hole, what is left between the page and us is this container. So nothing
of value may be in it. Nothing here is built or deployed yet.

## What Chrome's unprivileged user could open on the build machine (looked at on Dec 24, 2026: kinds and counts only)
| What | Finding |
|---|---|
| Work folders, notes, briefs, patch backups of all teams | readable, tens of thousands of files |
| Temporary folders and shared memory, other programs' files included | readable, and `/tmp` and `/var/tmp` writable |
| System configuration, names of the machine's users, installed programs | readable |
| root's home, its settings and keys, password hashes, TLS keys, `/data` | closed |
| Other processes and their environments | not visible: Chrome has a process list of its own |
| Its own environment | four harmless names: `PATH`, `HOME`, `TMPDIR`, `LANG` |
| Network | none, only an unused loopback device |
| Unix sockets lying in the file system | three could be opened. A missing network does **not** close these |

The page's own process sees less: Chrome gives it an empty file root and a system-call filter. The table is what a
hole in Chrome's outer process would open. On this machine that is too much for real sites; it was accepted for local
test sites only.

## What the container must look like
1. **Its own.** One container for Arachne alone. No other service, no shared process or network space, no Docker socket.
2. **No secret within Chrome's reach.** Arachne needs one, the ledger token (with `--send-to` two more, for seo-py). It belongs to Arachne's user, not to
   Chrome's, and is never in an environment Chrome inherits (the code starts Chrome with the four names above). Better:
   the renderer in a second container without any secret, spoken to over a pipe or a private socket. Not built.
3. **Read-only root.** Writable are only Arachne's data volume (mode 0700, Arachne's user) and a small in-memory `/tmp`
   without `exec`, emptied at the start.
4. **No volume of another service**, no host folder, no source checkout, no backups.
5. **Two users.** Arachne under one, Chrome under another (today: 65534), neither of them root for longer than the start.
   No added capability, `no-new-privileges` for everything Chrome starts.
6. **No sockets in the file system** that Chrome's user can open.
7. **Limits** on memory, processes and CPU from outside, beside the ones in the code.
8. **Outgoing network** only to ports 80 and 443 of public addresses, enforced by the platform too, and to the ledger (with `--send-to` also to seo-py).
   Private ranges and the platform's metadata address closed.
9. **Chrome pinned by digest and updated on a schedule.** The older it is, the more holes in it are known.

## Points that pull against each other
- The code gives Chrome an empty network with `unshare`. That takes either a start as root (which 5 wants short) or
  permission for unprivileged user namespaces. Whether the chosen platform allows either is **not known**. Where it does
  not, `Renderer` raises `RendererUnavailable` and a crawl with rendering does not start. That is on purpose; it must
  not be softened to rendering with a network.
- Crawls without rendering need none of this from the platform.

## To check in the built image, as Chrome's user
No file of Arachne's data volume opens; no name of a secret is in the environment; nothing outside `/tmp` can be written;
no socket opens; no network device beside loopback. Until a script checks this in the image, it is a list, not a fact.
