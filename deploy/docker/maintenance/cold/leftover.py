"""One rule for every control file: os.replace is the publication. A .tmp that is left was never published, and nothing was done on the strength of it,
because every effect follows its publication. So the file itself counts. What is left is put aside with its content, and whoever finds it at a
start does not open by itself afterwards: a person gives the command reopen."""
import os,re,threading
from pathlib import Path
from owner_wire import Refused
WRITING=threading.RLock() # nobody takes the .tmp of a write that is going on in this process
KEPT=4;FOLDER='leftovers';MARK='interrupted-write'
def sync(folder):
 fd=os.open(folder,os.O_RDONLY)
 try:os.fsync(fd)
 finally:os.close(fd)
def aside(tmp,root=None,name=FOLDER,keep=KEPT):
 """Moves one leftover into a folder of the control folder where the newest few stay; True if there was one."""
 tmp=Path(tmp);root=Path(root or tmp.parent)
 with WRITING:
  if not tmp.is_symlink() and not tmp.exists():return False
  if tmp.is_dir() and not tmp.is_symlink():raise Refused('leftover is no file')
  folder=root/name
  if folder.is_symlink():raise Refused('leftover is no file')
  folder.mkdir(mode=0o700,exist_ok=True)
  old=sorted((p for p in folder.iterdir() if re.fullmatch('[0-9]{1,18}-.*',p.name)),key=lambda p:int(p.name.split('-')[0]))
  os.replace(tmp,folder/('%d-%s'%(int(old[-1].name.split('-')[0])+1 if old else 1,tmp.name)));sync(folder);sync(tmp.parent);sync(root)
  for p in old[:max(0,len(old)+1-keep)]:p.unlink()
  return True
def sweep(root,first):
 """At a start, with the folder's process lock held: all of them at once, in every folder below. first() makes the doubt durable before anything is moved."""
 root=Path(root);found=[p for p in sorted(root.rglob('*.tmp')) if p.parent.parent!=root or p.parent.name not in (FOLDER,'given-up')]
 if found:
  first()
  for p in found:aside(p,root)
 return len(found)
def mark(root):
 """The coordinator's doubt. It outlives restarts."""
 fd=os.open(Path(root)/MARK,os.O_CREAT|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd);sync(root)
def marked(root):p=Path(root)/MARK;return p.exists() or p.is_symlink()
def settled(root):
 if marked(root):(Path(root)/MARK).unlink();sync(root)
