"""Where the last good backup is: its exact locator, in a file of its own that nothing moves, counts or clears. A restore needs exactly this.

It is written before run.json says that the backup is complete, and only a newer good backup replaces it."""
from pathlib import Path
from owner_wire import Refused,decode
from metadata_retirement import read,save
from given_up import complete
NAME='last-good.json'
def load(root):
 path=Path(root)/NAME
 return decode(read(path)) if path.exists() else None
def value(doc):
 p=doc['catalog_proof'];return {'schema':1,'run':doc['run'],'due':(doc.get('schedule')or{}).get('due'),**{k:p[k] for k in ('locator','catalog_sha256','catalog_snapshot')}}
def keep(root,doc):
 """Before this document is published. Nothing to do unless its backup is complete."""
 if not complete(doc):return
 new=value(doc);old=load(root)
 if old is None or old['run']!=new['run'] and not (old['due'] and new['due'] and new['due']<old['due']):save(Path(root)/NAME,new)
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
