"""Bounded application source inventory; no fixture capture backend.

The limit is one of the backup. stored() asks for none: it is for a stop, an opening and the note of a clean stop, which only compare a store with itself."""
import hashlib
from pathlib import Path
from owner_wire import Refused
SOURCE_LIMIT=512*1024;SOURCE_FILES=32
class Over(Refused,ValueError):pass
class Strange(Refused,ValueError):pass
def entries(source):
 """The files of a store, sorted; a link or anything else that is no file and no folder is refused."""
 out=[]
 for p in sorted(Path(source).rglob('*')):
  if p.is_symlink():raise Strange('strange entry in the store')
  if p.is_file():out.append(p)
  elif not p.is_dir() and p.exists():raise Strange('strange entry in the store') # what an application has just removed is no entry
 return out
def sizes(source):
 """(bytes, files) of a store of any size, also while its application writes."""
 size=n=0
 for p in entries(source):
  try:size+=p.stat().st_size;n+=1
  except FileNotFoundError:pass
 return size,n
def stored(source,member=None):
 """The whole store, of any size: name, bytes and digest of every file. In pieces, so that a large one needs no memory."""
 for last in (False,False,True):
  out={}
  try:
   for p in entries(source):
    h=hashlib.sha256();n=0
    with open(p,'rb') as f:
     while part:=f.read(1048576):h.update(part);n+=len(part)
    out[str(p.relative_to(source))]={'bytes':n,'sha256':h.hexdigest()}
   return out
  except FileNotFoundError: # a running application has just replaced it: listed anew
   if last:raise
def source_inventory(source,member=None):
 """What a backup may take."""
 from member_limits import limits
 size,n=sizes(source)
 if n>SOURCE_FILES or size>(SOURCE_LIMIT if member is None else limits(member)['source']):raise Over('store over its backup limit')
 return stored(source)
