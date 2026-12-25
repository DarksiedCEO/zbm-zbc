"""Bounded application source inventory; no fixture capture backend."""
from pathlib import Path
import gate3_restic as engine
SOURCE_LIMIT=512*1024
def source_inventory(source,member=None):
 from member_limits import limits
 from capacity_policy import SOURCE_FILES
 limit=SOURCE_LIMIT if member is None else limits(member)['source']
 source=Path(source);files=[];size=0
 for p in source.rglob('*'):
  if p.is_symlink() or not(p.is_dir() or p.is_file()):raise ValueError('source entry refused')
  if p.is_file():
   files.append(p);size+=p.stat().st_size
   if len(files)>SOURCE_FILES or size>limit:raise ValueError('test source envelope exceeded')
 return engine.inventory(source)

def source_size(source):
 """How big the store is, whatever its limits say: the watch must see a store that is over them. Follows no link, reads no content."""
 size=count=seen=0
 for base,dirs,names in __import__('os').walk(source,followlinks=False):
  for name in names:
   seen+=1
   if seen>65536:raise ValueError('source entries not countable')
   try:st=(Path(base)/name).lstat()
   except FileNotFoundError:continue # a temporary file of the running application
   size+=st.st_size;count+=1
 return {'source_bytes':size,'source_files':count}
