"""One rule for every control file: os.replace is the publication. A .tmp that is left was never published, and nothing was done on the strength of it,
because every effect follows its publication. So the file itself counts. What is left is put aside with its content, and whoever finds it at a
start does not open by itself afterwards: a person gives the command reopen.

publish() is the one writer of all these files (test_one_writer.py finds any other)."""
import os,re,threading,time
from pathlib import Path
from owner_wire import Refused
WRITING=threading.RLock() # nobody takes the .tmp of a write that is going on in this process
KEPT=4;FOLDER='leftovers';MARK='interrupted-write'
def sync(folder):
 for last in (False,False,True): # no descriptor for a moment is no reason to stop
  try:
   fd=os.open(folder,os.O_RDONLY)
   try:os.fsync(fd)
   finally:os.close(fd)
   return
  except OSError:
   if last:raise
   time.sleep(.05)
def publish(path,raw,*,tmp=None,then=None,keep=True):
 """Atomic replacement. then: what the writer keeps in memory; it changes in the same moment as the file, so that the two never differ, whatever fails
 after that. keep=False: a folder in which nothing else may stand (the runs in the backup folder); the leftover is only removed there."""
 path=Path(path);tmp=Path(tmp or path.with_name(path.name+'.tmp'))
 with WRITING:
  if path.is_symlink():raise Refused('metadata destination symlink')
  if keep:aside(tmp)
  else:tmp.unlink(missing_ok=True)
  fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
  try:
   done=0
   while done<len(raw):
    n=os.write(fd,raw[done:])
    if type(n)is not int or not 0<n<=len(raw)-done:raise Refused('metadata write progress')
    done+=n
   os.fsync(fd)
  finally:os.close(fd)
  os.replace(tmp,path)
  if then:then()
  sync(path.parent)
def aside(tmp,root=None,name=FOLDER,keep=KEPT):
 """Moves one leftover into a folder of the control folder where the newest few stay; True if there was one."""
 tmp=Path(tmp);root=Path(root or tmp.parent)
 with WRITING:
  if not tmp.is_symlink() and not tmp.exists():return False
  if tmp.is_dir() and not tmp.is_symlink():raise Refused('leftover is no file')
  folder=root/name
  if folder.is_symlink():raise Refused('leftover is no file')
  try:folder.mkdir(mode=0o700,exist_ok=True)
  except OSError: # not even a folder fits on this volume: the leftover was never published, and it gives its place back
   tmp.unlink();sync(tmp.parent);return True
  old=sorted((p for p in folder.iterdir() if re.fullmatch('[0-9]{1,18}-.*',p.name)),key=lambda p:int(p.name.split('-')[0]))
  os.replace(tmp,folder/('%d-%s'%(int(old[-1].name.split('-')[0])+1 if old else 1,tmp.name)));sync(folder);sync(tmp.parent);sync(root)
  for p in old[:max(0,len(old)+1-keep)]:p.unlink()
  return True
def sweep(root,first):
 """At a start, with the folder's process lock held: all of them at once, in every folder below. first() makes the doubt durable before anything is moved."""
 root=Path(root);found=[p for p in sorted(root.rglob('*.tmp')) if p.parent.parent!=root or p.parent.name not in (FOLDER,'given-up')]
 if found:
  first(found)
  for p in found:aside(p,root)
 return len(found)
def mark(root,found=()):
 """The coordinator's doubt. It outlives restarts. On a volume without a free place one of the leftovers itself becomes the mark."""
 try:fd=os.open(Path(root)/MARK,os.O_CREAT|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd)
 except OSError:
  if not found:raise
  os.replace(found[0],Path(root)/MARK)
 sync(root)
def there(path):
 """Is anything at this place, also a link to nothing? Only a clear no is a no: a disk that gives an error raises (os.path.exists and lexists say no to every error)."""
 try:os.lstat(path);return True
 except (FileNotFoundError,NotADirectoryError):return False
def marked(root):return there(Path(root)/MARK)
def settled(root):
 if marked(root):(Path(root)/MARK).unlink();sync(root)
