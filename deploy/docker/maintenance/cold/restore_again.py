"""A recovery can be tried again until it has opened. What a broken try left on the volume of a service may be put away only if it says itself that a restore of
exactly this copy has put it there, and that its service was never opened. A volume that says anything else, or does not say it clearly, is refused with a word
of its own, and not one byte of it changes.

Of this restore: member-restore-intent.json is written when the volume was found empty, before the first byte. Never opened: the control file knows of no
publication (not even one that was only begun), no reopening and no backup, and nothing else lies there that only a business in use writes. member-restore-owner.json
says that there was a control file: if that is gone, nobody knows any more. member-restore-away.json is written before the first removal: a cut there goes on
emptying and is never taken for a store."""
import fcntl,os,re,shutil,stat
from pathlib import Path
from owner_wire import Refused,canonical,decode
from leftover import publish,sync
from metadata_retirement import read
from original_repair import LOCK
JOURNAL='owner-state.json';HELD='owner-state.lock'
INTENT='member-restore-intent.json';COMPLETE='member-restore-complete.json';OWNER='member-restore-owner.json';AWAY='member-restore-away.json';SCRATCH='member-restore-scratch'
PROOF={'schema','member','set_id','catalog_snapshot','catalog_sha256','snapshot','manifest_sha256','application_start'}
BEFORE={HELD,SCRATCH,INTENT+'.tmp'} # all that can lie there before the first byte
OURS=re.compile(r'owner-state\.(json|lock|tmp)|member-restore-(intent|complete|owner|away)\.json(\.tmp)?|member-restore-scratch|leftovers|child-[1-9][0-9]{0,9}(\.old)?\.log')
FOREIGN='this volume holds a store of no restore';ANOTHER='this volume holds the restore of another copy';OPENED='this service was opened after its restore'
UNCLEAR='a control file of this volume is missing or unreadable';RUNS='its program does not end; deploy it again first'
def folder(path):
 st=path.lstat()
 if not stat.S_ISDIR(st.st_mode) or path.resolve()!=path:raise Refused(UNCLEAR)
 return st.st_dev
def record(path):
 try:return decode(read(path,524288))
 except (OSError,Refused):raise Refused(UNCLEAR) from None
def plain(path,device):
 """Only folders and files of this volume, and no second name of a file elsewhere."""
 for p in (path,*(path.rglob('*') if not path.is_symlink() and path.is_dir() else ())):
  st=p.lstat()
  if st.st_dev!=device or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode) and st.st_nlink==1):raise Refused(UNCLEAR)
def unopened(j,member):
 if type(j)is not dict or j.get('member')!=member or type(j.get('operations'))is not dict:raise Refused(UNCLEAR)
 if set(j)-{'schema','member','boot','run','operations','last_recovery'} or any(type(v)is not dict or v.get('action')not in ('start','verify') for v in j['operations'].values()):raise Refused(OPENED)
def look(root,member,locator):
 """Changes nothing. FRESH: an empty volume. AGAIN: what is there may be put away. AWAY: somebody was cut off while doing that. Everything else is refused."""
 root=Path(root);store=root/member;control=root/'control';backup=root/'backup'
 try:
  device=folder(root)
  if {folder(store),folder(control)}!={device}:raise Refused(UNCLEAR)
  names={p.name for p in control.iterdir()};held=any(store.iterdir());copies=backup.is_symlink() or backup.exists() and any(backup.iterdir())
 except OSError:raise Refused(UNCLEAR) from None
 going=AWAY in names
 if going:
  v=record(control/AWAY)
  if type(v)is not dict or set(v)!={'schema','member','locator'} or v['member']!=member:raise Refused(UNCLEAR)
  if v['locator']!=locator:raise Refused(ANOTHER)
 elif not held and not copies and names<=BEFORE:return 'FRESH'
 elif INTENT not in names:raise Refused(FOREIGN)
 if copies or any(not OURS.fullmatch(n) for n in names):raise Refused(OPENED)
 if INTENT in names:
  v=record(control/INTENT)
  if type(v)is not dict or set(v)!=PROOF or v['member']!=member:raise Refused(UNCLEAR)
  if (v['set_id'],v['catalog_snapshot'],v['catalog_sha256'])!=tuple(locator[k] for k in ('set_id','snapshot','catalog_sha256')):raise Refused(ANOTHER)
 if JOURNAL in names:
  unopened(record(control/JOURNAL),member)
  if COMPLETE not in names and not going:raise Refused(UNCLEAR)
 elif not going and (OWNER in names or any(n.startswith(('child-','leftovers')) for n in names)):raise Refused(UNCLEAR)
 if COMPLETE in names and not going and record(control/COMPLETE)!=v:raise Refused(UNCLEAR)
 try:
  for p in (store,*(control/n for n in names)):plain(p,device)
 except OSError:raise Refused(UNCLEAR) from None
 return 'AWAY' if going else 'AGAIN'
def remove(path):
 if path.is_dir() and not path.is_symlink():shutil.rmtree(path)
 else:path.unlink()
def put_away(root,member,locator,ended):
 """ended: raises unless the application and all of its supervisor have ended. The whole proof is asked again under both locks, right before the first removal."""
 root=Path(root);store=root/member;control=root/'control';look(root,member,locator);held=[]
 try:
  for lock in (control/HELD,store/LOCK[member]):
   if lock==control/HELD or lock.exists() or lock.is_symlink():
    try:held.append(os.open(lock,os.O_RDWR|os.O_NOFOLLOW|(os.O_CREAT if lock==control/HELD else 0),0o600));fcntl.flock(held[-1],fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:raise Refused(RUNS) from None
  ended();found=look(root,member,locator)
  if found!='FRESH':
   if found=='AGAIN':publish(control/AWAY,canonical({'schema':'member-restore-away-v1','member':member,'locator':locator}))
   for p in store.iterdir():remove(p)
   os.chown(store,os.geteuid(),os.getegid());store.chmod(0o700);sync(store)
  for p in list(control.iterdir()):
   if p.name not in (HELD,AWAY):remove(p)
  sync(control)
  if found!='FRESH':(control/AWAY).unlink();sync(control) # an empty volume again, as it was when the first try began
  return found
 finally:
  for fd in held:os.close(fd)
def unfinished(root):
 """Not a store: a restore was cut off here, or is being put away. No ordinary service starts on it."""
 control=Path(root)/'control';there=lambda n:(control/n).exists() or (control/n).is_symlink()
 return there(AWAY) or there(INTENT) and not there(COMPLETE)
