"""Where the last good backup is: its exact locator, in a file of its own that nothing moves, counts or clears. A restore needs exactly this.

It is written before run.json says that the backup is complete, and only a newer good backup replaces it.
A volume can be lost, and with it the only copy (item 101). So the last three stand on all six volumes, each written there by the program that has checked it against B2, and one mail after each good backup carries the newest
as text. Nothing of it is secret: without the key of B2 and the password of the copies it opens nothing."""
import hashlib,re,time
from datetime import datetime,timezone
from pathlib import Path
from owner_wire import Refused,canonical,decode
from metadata_retirement import read,save
from given_up import complete
from leftover import aside,there
from b2_catalog import CATBASE as CATALOGS
NAME='last-good.json';THREE='last-good-three.json';MOST=3
KEYS={'schema','set_id','repository','snapshot','catalog_sha256','members_sha256','seals_sha256'}
def locates(v):
 """Exactly what a recovery takes (packaged_restore.selection); a test lays the two against each other."""
 return type(v)is dict and set(v)==KEYS and all(fits(k,v) for k in KEYS)
def fits(k,v):
 """One field of it."""
 x=v[k]
 return x=='b2-catalog-locator-v1' if k=='schema' else x==CATALOGS+str(v['set_id']) if k=='repository' else type(x)is str and re.fullmatch('cold-[0-9a-f]{32}' if k=='set_id' else '[0-9a-f]{64}',x)is not None
def entry(at,locator):
 """What a person puts behind "selection": in the request of a recovery, the same in the mail and in the files: when the backup was made, where it is, and a check over both, which says whether something was lost or changed on the way."""
 v={'cutoff_utc':datetime.fromtimestamp(at,timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),'locator':locator};return {'check':check(v),**v}
def check(v):return hashlib.sha256(canonical({k:v[k] for k in ('cutoff_utc','locator')})).hexdigest()[:16]
def intact(x):return type(x)is dict and set(x)=={'check','cutoff_utc','locator'} and locates(x['locator']) and type(x['cutoff_utc'])is str and x['check']==check(x)
def three(root):
 """The newest first. What cannot be read is put aside: the next good backup begins it anew, and five others have it."""
 path=Path(root)/THREE
 if not there(path):return [] # only a clear no: a disk that gives an error raises, or the next writing would begin the list anew
 try:
  v=decode(read(path))
  if type(v)is not list or len(v)>MOST or not all(map(intact,v)):raise Refused('locator file')
  return v
 except (Refused,ValueError):aside(path,Path(root));return []
def remember(root,locator,at=None):
 """at: when it was made; what was written after that is not in it. Never the reason that a backup fails."""
 try:
  if not locates(locator):return
  old=three(root)
  if not old or old[0]['locator']!=locator:save(Path(root)/THREE,[entry(int(at or time.time()),locator),*old][:MOST])
 except (Refused,OSError):pass
def load(root):
 """None also if nobody can read it: it is information, and keeps no program from starting or reporting."""
 path=Path(root)/NAME
 if not path.exists():return None
 try:
  v=decode(read(path))
  if type(v)is not dict or set(v)!={'schema','run','due','made','locator','catalog_sha256','catalog_snapshot'} or type(v['made'])is not int or v['due']is not None and type(v['due'])is not int:raise Refused('locator file')
  return v
 except (Refused,ValueError):aside(path,Path(root));return None
 except OSError:return None
def value(doc):
 p=doc['catalog_proof'];due=(doc.get('schedule')or{}).get('due');return {'schema':1,'run':doc['run'],'due':due,'made':due or int(time.time()),**{k:p[k] for k in ('locator','catalog_sha256','catalog_snapshot')}}
def keep(root,doc):
 """Before this document is published. Nothing to do unless its backup is complete."""
 if not complete(doc):return
 new=value(doc);old=load(root)
 if old is None or old['run']!=new['run'] and not (old['due'] and new['due'] and new['due']<old['due']<=time.time()+900): # a due in the future was the word of a wrong clock
  save(Path(root)/NAME,new);remember(root,new['locator'],new['made'])
def missing(root,doc):
 """run.json names a last good backup, and its locator is not known."""
 good=doc.get('last_success');return bool(good) and (load(root) or {}).get('run')!=good['run']
def find(root,doc):
 """Once, for a volume from before this file: the locator still stands in what the advance to the next run left."""
 root=Path(root);keep(root,doc)
 if not missing(root,doc):return
 for path in [root/'advance.json',root/'run-before-rearm.json',*sorted((root/'given-up').glob('*-advance.json')),*sorted((root/'repair-archives').glob('*/repaired-original.json'))]:
  if not path.is_file() or path.is_symlink():continue
  try:v=decode(read(path));old=v.get('old',v)
  except (Refused,ValueError,AttributeError):continue
  if type(old)is dict and old.get('run')==doc['last_success']['run'] and complete(old) and all(old['catalog_proof'][k]==doc['last_success'][k] for k in ('catalog_sha256','catalog_snapshot')):return save(root/NAME,value(old))
