"""A recovery can be tried again until it has opened. What a broken try left on the volume of a service may be put away only if it says itself that a restore of
exactly this copy has put it there, and that its service was never opened. A volume that says anything else, or does not say it clearly, is refused with a word
of its own, and not one byte of it changes.

Of this restore: member-restore-intent.json is written when the volume was found empty, before the first byte. Never opened: the control file knows of no
publication (not even one that was only begun), no reopening and no backup, and nothing else lies there that only a business in use writes. member-restore-owner.json
says that there was a control file: if that is gone, nobody knows any more. member-restore-away.json is written before the first removal: a cut there goes on
emptying and is never taken for a store."""
import fcntl,hashlib,os,re,shutil,stat,time
from pathlib import Path
from owner_wire import Refused,canonical,decode
from leftover import publish,sync
from metadata_retirement import read
from original_repair import LOCK
from restore_files import INTENT,COMPLETE,OWNER,AWAY,SCRATCH,unfinished
JOURNAL='owner-state.json';HELD='owner-state.lock'
PROOF={'schema','member','set_id','catalog_snapshot','catalog_sha256','snapshot','manifest_sha256','application_start'}
BEFORE={HELD,SCRATCH,INTENT+'.tmp'} # all that can lie there before the first byte
OURS=re.compile(r'owner-state\.(json|lock|tmp)|member-restore-(intent|complete|owner|away)\.json(\.tmp)?|member-restore-scratch|leftovers|money-(hold(-asked)?|line(-2)?)\.json(\.tmp)?|child-[1-9][0-9]{0,9}(\.old)?\.log')
FOREIGN='this volume holds a store of no restore';ANOTHER='this volume holds the restore of another copy';OPENED='this service was opened after its restore'
UNCLEAR='a control file of this volume is missing or unreadable';RUNS='its program does not end; deploy it again first'
EMPTY='this service waits for a restore on an empty volume'
HOLDS='this service holds its own store and is started in the wrong mode'
UNPROVED='this restored store is not proved; the role recover and recover-trigger come first'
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
def nothing(store,control,copies,names,member):
 """Nothing that anybody could lose: also if an ordinary supervisor was started here by mistake, found no store and did nothing."""
 if any(store.iterdir()) or copies or names-BEFORE-{JOURNAL}:return False
 if JOURNAL not in names:return True
 j=record(control/JOURNAL);return type(j)is dict and set(j)=={'schema','member','boot','run','operations'} and (j['member'],j['run'],j['operations'])==(member,None,{})
def look(root,member,locator):
 """once(), and once more before it says that something is unclear: an application that still runs may have replaced a file at that very moment."""
 try:return once(root,member,locator)
 except Refused as exc:
  if str(exc)!=UNCLEAR:raise
 time.sleep(.1);return once(root,member,locator)
def once(root,member,locator):
 """Changes nothing. FRESH: an empty volume. AGAIN: what is there may be put away. AWAY: somebody was cut off while doing that. Everything else is refused."""
 root=Path(root);store=root/member;control=root/'control';backup=root/'backup'
 try:
  device=folder(root)
  if {folder(store),folder(control)}!={device}:raise Refused(UNCLEAR)
  names={p.name for p in control.iterdir()};copies=backup.is_symlink() or backup.exists() and any(backup.iterdir())
 except OSError:raise Refused(UNCLEAR) from None
 going=AWAY in names
 if going:
  v=record(control/AWAY)
  if type(v)is not dict or set(v)!={'schema','member','locator'} or v['member']!=member:raise Refused(UNCLEAR)
  if v['locator']!=locator:raise Refused(ANOTHER)
 elif nothing(store,control,copies,names,member):return 'FRESH'
 elif INTENT not in names:raise Refused(FOREIGN)
 if copies or any(not OURS.fullmatch(n) for n in names):raise Refused(OPENED)
 if INTENT in names:
  v=record(control/INTENT)
  if type(v)is not dict or set(v)!=PROOF or v['member']!=member:raise Refused(UNCLEAR)
  if (v['set_id'],v['catalog_snapshot'],v['catalog_sha256'])!=tuple(locator[k] for k in ('set_id','snapshot','catalog_sha256')):raise Refused(ANOTHER)
 if JOURNAL in names:
  unopened(record(control/JOURNAL),member)
  if COMPLETE not in names and not going:raise Refused(UNCLEAR)
 elif not going and (OWNER in names or any(n.startswith(('child-','leftovers')) for n in names) or COMPLETE in names and not untouched(store,member,v)):raise Refused(UNCLEAR)
 if COMPLETE in names and not going and record(control/COMPLETE)!=v:raise Refused(UNCLEAR)
 try:
  for p in (store,*(control/n for n in names)):plain(p,device)
 except OSError:raise Refused(UNCLEAR) from None
 return 'AWAY' if going else 'AGAIN'
def untouched(store,member,proof):
 """Without a control file no application was ever started here: then the store is still, byte for byte, what the restore wrote."""
 from cold_capture import stored
 try:return hashlib.sha256(canonical({'member':member,'set_id':proof['set_id'],'files':stored(store)})).hexdigest()==proof['manifest_sha256']
 except (OSError,RuntimeError):return False
def holds(root,member):
 """What lies on the volume of a service that was started for a restore. Every word about a volume is said after this look, never before it. It ends without a word only if a restore
 lies there that is proved and was never opened."""
 root=Path(root);store=root/member;control=root/'control';backup=root/'backup'
 try:
  top={p.name for p in root.iterdir()};names={p.name for p in control.iterdir()} if 'control' in top else set();copies='backup' in top and any(backup.iterdir())
  if top-{member,'control','backup','lost+found'}:raise Refused(UNCLEAR) # the volume of something else
  if not names&{INTENT,COMPLETE,OWNER,AWAY}:
   if member not in top and not names and not copies or member in top and nothing(store,control,copies,names,member):raise Refused(EMPTY)
   raise Refused(HOLDS)
  if JOURNAL not in names or type(record(control/JOURNAL).get('last_recovery'))is not dict or unfinished(root):raise Refused(UNPROVED)
 except (OSError,AttributeError):raise Refused(UNCLEAR) from None
def copy_of(v):return {k:v[k] for k in ('set_id','catalog_snapshot','catalog_sha256')}
def unproved(root,journal):
 """A restore has filled this volume, and no coordinator has proved it: last_recovery comes into the control file only with the permit of the one that has
 reconciled everything (recovery_bootstrap). -> None, or which copy it is ({} if that cannot be read). It asks nobody: what the coordinator is, knows or has lost does not matter."""
 control=Path(root);names={p.name for p in control.iterdir()}
 if not names&{INTENT,COMPLETE,OWNER,AWAY} or type((journal.get('last_recovery')or{}).get('proof'))is dict and AWAY not in names:return None
 try:v=record(control/INTENT);return copy_of(v) if AWAY not in names and COMPLETE in names and set(v)==PROOF else {}
 except (Refused,TypeError):return {}
def require_proved(o):
 if unproved(o.root,o.journal.doc)is not None:raise Refused(UNPROVED)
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
   if found=='AGAIN':publish(control/AWAY,canonical({'schema':'member-restore-away-v1','member':member,'locator':locator}),keep=False)
   for p in store.iterdir():remove(p)
   os.chown(store,os.geteuid(),os.getegid());store.chmod(0o700);sync(store)
  for p in list(control.iterdir()):
   if p.name not in (HELD,AWAY):remove(p)
  sync(control)
  if found!='FRESH':(control/AWAY).unlink();sync(control) # an empty volume again, as it was when the first try began
  return found
 finally:
  for fd in held:os.close(fd)
