# Gate 5: when the runner says "contact the coordinator" (DRAFT, 2026-12-25)

For the coordinator, with Andre at the Mac. Nobody else puts anything back.
The commands for macOS below were NOT tried on a Mac yet. Try each on the practice run first (dry run).

## Always first, in this order
1. Does a command still run in another Terminal window? Let it come to its own end: do not close its window, do not press Ctrl-C, answer no question in it. The credential writer above all: it writes values one after the
   other and can be started only once. If it asks for a hidden value and we do not want to go on, leave the question open until this page is read to the end: unanswered, the writer ends by itself after about an hour, and nothing was written. Only if something wrong is being written right now: Ctrl-C in ITS window.
   That ends the run, and some values may be written.
   Then give no further command in any run. Copy the whole last screen of every window.
2. Change nothing on Railway: no commit, deploy, redeploy, rollback. Looking is allowed.
3. Copy, do not move: the run directory, `~/.codex/private/.gate5-evidence-used` and `.gate5-stops`, to another disk, with date and time in the name (`cp -Rp`). **Never to a place below `~/.codex/private`.**
4. Write down: which backups or restores happened (Time Machine, a new Mac, "reset keychain", a cleaning program), and when.
5. Find out how far the run got AT LEAST. Not from one place, from all of them; the furthest one counts:
   - the highest `rec-NNNN.json` in the run directory AND in every copy on the other disk (checklist, "The copy after every step"),
   - the Terminal screens, and Andre's notes,
   - Railway: which steps left something (new services, variable names, deployments and their times).

   This only ever says that a step WAS begun. It never proves that the step was finished, or that nothing more happened after it: the last copy can be older than the last act.
   **Without copies** only Railway and the screens are left. Then no file and no keychain can be proven to be the newest, nothing is laid back, and the run is given up (states 1 to 4).

**The one danger.** A step that starts once (secret-provision, compliance-commission) starts twice when everything on the Mac is equally old. Then nothing on the Mac contradicts anything. So "it all fits together" proves nothing; only point 5 does.

## What proves which copy is the newest
| Thing | Proof | No proof |
|---|---|---|
| a record of the run | its sha256 is the one that the next record names as `prev_record_sha256`; for the last record, the one in the keychain's head | file date, size, name |
| the last record | the head in the keychain: `<number>:<sha256>:<status>` | that `status` says VALID |
| the keychain | no copy anywhere holds a record with a higher number than its head. That proves only: it is not older than the last copy. So the last copy must be one of after the last PASS anybody saw | that it opens and answers |
| the record of used evidence | its number of files, and the last one, fit the keychain's count AND the keychain is proven as above | its size alone (red team 26, REV-1) |

Reading the head (it is no secret): `security find-generic-password -a zbm-gate5-sitting -s zbm-gate5-sitting.<run id>.head -w`
The run id stands in `manifest.json`. The hash of a file: `shasum -a 256 rec-0007.json`.
**Never read the item that ends in `.key`: that one is a secret.** Never write, change or delete an item of the keychain by hand.

## State by state
**1. A record or the manifest is missing or damaged** (`status`: chain `INVALID:RECORD_...`, `MANIFEST_...`)
- Look: the head; the copies. Take the copy of exactly that file whose sha256 is proven as above.
- May be done: only if the keychain is proven to be the newest: lay that one file into the SAME directory (not a copy of the directory), then `status`. It must say VALID and show the step that point 5 found.
- Given up: no copy with the right sha256. `stop`, then a new run, if no one-time step was begun; otherwise state 6.

**2. The keychain is older than the files** (`repair` says "it is older than the files", or a copy has a higher record number than the head)
- Look: was there a restore, or only a power cut? With a power cut exactly one record is ahead.
- A power cut: that one record is the run's own, but the runner never corrects the key store. The run is given up too.
- Never: put back a login keychain. It holds all of Andre's passwords, and it is the very act that makes everything equally old.
- Never: take away the newer records so that it fits.
- Given up, always: a keychain that is older than the files ends the run. `stop`; look at state 6 before any new run.

**3. An item of the run is missing in the keychain** (`KEYSTORE_ITEM_MISSING`, "the key of this run is not in the keychain any more")
- Look: is this the Mac and the user of the run? If not, go there; nothing is lost.
- Otherwise the keychain was reset. As state 2: no keychain is put back, the run is given up. The one-time marks were in it too, so state 6 before any new run.

**4. The record of used evidence does not fit** (`EVIDENCE_REGISTRY_...`, `EVIDENCE_MARKER_...`)
- It belongs to ALL runs. Look at point 5 for every run directory, not only this one.
- May be done: only if the keychain is proven to be the newest: lay back the copy whose number of files is the keychain's count, taken after the last command of any run. The runner checks the chain of hashes itself.
- Something foreign lies in it (`.DS_Store`): copy it away first, then remove that one file and nothing else.
- Never: lay back a copy because the runner accepts it. It accepts one that is as old as the keychain.
- Given up: no proven copy. Then no run on this Mac goes on, and a new start needs state 6.

**5. The directory** (`RUN_DIR_MISSING`, `RUN_DIR_NOT_BOUND_TO_MANIFEST`)
- Look: disk not connected? Renamed or moved on the same disk? `ls -i` shows its number; the number in the manifest is `run_dir_ino`.
- May be done: connect the disk; rename the ORIGINAL (same number) back to its old name. Two directories exchanged: rename each back.
- Never: a copy under the old name. It has another number and is refused, rightly.
- Given up: the original is deleted. `stop` (it works without the directory), state 6, new run.

**6. A one-time step is in doubt** (`ONE_TIME_LATCH_LOST`, `..._ITS_RECORD_IS_GONE`, `..._BEGUN_IN_ANOTHER_DIRECTORY`, `..._NOT_KNOWN_FROM_ANOTHER_DIRECTORY`)
- Look on Railway, before anything else.
  secret-provision: which names of the credential plan are set, on which services? One is enough: the writer ran.
  compliance-commission: did the one-shot run (deployments and log of Compliance)? Is its store still empty?
- `..._NOT_KNOWN_...` only: if the named directory is a disk that is away, connect it. If a record in it is damaged: state 1 for that directory. Never move the directory away to get past the refusal.
- May be done in the program: nothing more. It never lets the step start again, by Andre's decision R6-Q1 (2026-12-21).
- If Railway proves that the step never ran: a new start needs a new decision of Andre and a reviewed change of the runner. Not on the day of the sitting.

**7. A one-time step is reserved for a run that is stopped or too late** (`reserved_for_this_run`, `can_begin_here: false`)
- The step never ran, and the program lets no run begin it. As the last line of state 6.

**8. The writer's file is missing or damaged** (`WRITER_STATE_...`, `status` of secret-provision)
- Look: which names are set on Railway? The copy of `writer-state.json`?
- May be done: lay back a copy only if it was made after the writer ended (its status is `COMPLETE_HOLD`) and names what Railway shows. Then close PASS.
- Otherwise close FAIL: the run ends. The values that are written stay on Railway and must be dealt with: that is a decision of its own.

**9. "It names another writing of the last record"** (`CHAIN_HEAD_MISMATCH` with that sentence)
- The files are right, the keychain took an old write last. Nothing repairs it. The run is lost: `stop`; state 6 before a new run.

**10. Too late** (`too_late`)
- Nothing is damaged. Commit and deploy nothing more. Decide together what stays on Railway until the next sitting.

## A run is given up when
- the furthest point of point 5 cannot be proven by a file or a keychain, or
- a proven copy is missing, or
- two of us do not agree which copy is the newest.

Then: `stop`, keep every copy, write down what Railway shows, and plan a new sitting. Giving up costs a new sitting. A second start of a one-time step cannot be taken back.

## Open
- Every macOS command on this page and the copy command of the checklist: to be tried in the dry run.
- States 6 and 7 have no way out in the program. If Andre wants one, it is a decision of its own (it changes R6-Q1).
