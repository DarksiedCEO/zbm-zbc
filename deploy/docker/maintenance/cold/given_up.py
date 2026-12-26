"""A backup that failed or broke off, and the way back to an open business.

Nothing copied yet (booked, refused, a stop that broke): `repair reopen` gives it up. A copy was begun (seal, upload, cleanup or later): reopen refuses
before it touches anything until a person has given `repair end-backup <run>`. That command opens and closes nothing. It writes down for good what every
owner had copied and what is in doubt, and tells the observer. No upload is taken for a good one, and none is forgotten; a store in doubt stays in doubt.
The stores are the originals, checked in full before anything opens; the last good backup in B2 stays what it is; the run gets a new number."""
import hashlib,re,shutil,time
from pathlib import Path
from owner_wire import Refused,MEMBERS,canonical,decode
from leftover import aside
from metadata_retirement import read,save,sync
PHASES=('OPEN','PUBLISHING','CLOSING','ALL_STOPPED_LOCKED','SEALING','ALL_SEALED','OPEN_SEALED','UPLOADING','REMOTE_VERIFIED','CLEANING','COMPLETE','RETIRING','RETIRED','FAILED','RECOVERY_REQUIRED','OPEN_REPAIRED')
KEYS={'schema','run','phase','boots','receipts','barrier','seals','last_success','rearm_identity','schedule'}
FILES=('completion.json','notifications/notification.json','advance.json','typed-repair-original.json','typed-cleanup-original.json','catalog-repair-original.json','cleanup-terminal-coordinator.json')
def idle(d):
 """The run of an open business with nothing under way."""
 return d['phase']=='OPEN' and not set(d)-KEYS and d.get('schedule')is None and d['seals']=={} and d['barrier']is None
def complete(d):
 """All five copies are proved in B2 and their local ones cleaned up: what is missing is bookkeeping."""
 return bool(d.get('catalog_proof')) and (d['phase']in ('COMPLETE','RETIRING','RETIRED') or set(d.get('cleaned')or ())==set(MEMBERS))
def successes(d):
 """Which last good backup the owners may know, and the one that counts from now on: this run's own if it was complete when it broke off."""
 old=d.get('last_success');p=d.get('catalog_proof')
 if complete(d):
  new={'run':d['run'],'catalog_sha256':p['catalog_sha256'],'catalog_snapshot':p['catalog_snapshot']};return [old,new],new
 return [old],old
def put_aside(root,names=FILES,good=None):
 """The coordinator's files about the run, so that none of them is taken for one of the next run. The newest eight stay. What belongs to the last good backup is not touched."""
 root=Path(root);more=[p.name for p in root.iterdir() if re.fullmatch('catalog-(resolution-)?cold-[0-9a-f]{32}[.]json',p.name) and not (good and good['run']in p.name)] if names is FILES else []
 for n in (*names,*more):aside(root/n,root,'given-up',8)
def tidy(backup):
 """No plain text of a copy stays, and of the sealed ones only the newest: more of them would leave no room for the next backup."""
 backup=Path(backup)
 if not backup.is_dir():return
 runs=sorted((p for p in backup.iterdir() if re.fullmatch('cold-[0-9a-f]{32}',p.name) and p.is_dir() and not p.is_symlink()),key=lambda p:p.stat().st_mtime_ns)
 for p in runs:
  for part in (p/'stage',p/'catalog-stage') if p is runs[-1] else (p,):
   if part.is_dir() and not part.is_symlink():shutil.rmtree(part)
 sync(backup)

COPY=('seal','upload','verify_remote','cleanup','retire');FIRST='a copy was begun; repair end-backup comes first';NAME='ended-backups.json';KEPT=64
def copied(d):return any(v.get('body',{}).get('action')in COPY for v in d['receipts'].values()) or d['seals']!={} or bool(d.get('catalog_proof'))
def ended(d):return type(d.get('ended'))is dict and d['ended'].get('run')==d['run']
def to_end(d):return copied(d) and not ended(d)
def command(d):return 'repair end-backup '+d['run']
def records(root):
 path=Path(root)/NAME;return decode(read(path)) if path.exists() else []
def preview(c):
 """What end-backup would write down now. It asks all five and changes nothing."""
 d=c.doc;run=d['run'];members={}
 if not copied(d):raise Refused('no copy was begun')
 if d['phase']not in PHASES:raise Refused('only idle advanced coordinator may rearm')
 for m in MEMBERS:
  c.about=m;v=c.clients[m].call('/status',{'member':m,'boot':'discover'})
  if v.get('member')!=m or v.get('run')not in (None,run):raise Refused('owner of another run')
  if v.get('busy')is not False:raise Refused('owner active') # a seal, an upload or a cleanup may still be going on
  asked={x['body']['action'] for x in d['receipts'].values() if x['body'].get('member')==m and x['body']['action']in COPY}
  # What the owner says; NOT_KNOWN if the coordinator asked for it and the owner has no word of it.
  members[m]={**dict.fromkeys(sorted(asked),'NOT_KNOWN'),**{x['action']:x['phase'] for x in v['operations'].values() if x['run']==run and x['action']in COPY}}
 c.about=None
 return {'run':run,'phase':d['phase'],'due':(d.get('schedule')or{}).get('due'),'members':members,'in_doubt':sorted(m+':'+a for m,x in members.items() for a,phase in x.items() if phase!='DONE'),'complete':complete(d)}
def digest(v):return hashlib.sha256(canonical(v)).hexdigest()
def end(c,shown):
 """Under c.control_lock with nothing under way. The record first, then the observer, then the run: broken off anywhere, it can be given again."""
 from coordinator_rearm import give_up
 run=c.doc['run']
 if not ended(c.doc):
  value=preview(c)
  if digest(value)!=shown:raise Refused('what was shown has changed')
  old=[v for v in records(c.root) if v['run']!=run]
  while len(old)>=KEPT:old.remove(next((v for v in old if not v['in_doubt']),old[0]))
  save(c.root/NAME,[*old,dict(value,ended=int(time.time()))])
  give_up(c)
  c.update(ended={'run':run,'sha256':shown})
  c.tell('BACKUP_ENDED_'+('COMPLETE' if value['complete'] else 'COPY_IN_DOUBT' if value['in_doubt'] else 'NOT_COMPLETE'))
 return status(c)
def status(c):
 return {'run':c.doc['run'],'to_end':to_end(c.doc),'ended':next((v for v in records(c.root) if v['run']==c.doc['run']),None) if ended(c.doc) else None}
def control(c,path,b):
 from scheduled_trigger import alive
 with c.control_lock:
  if c.normal_active or alive(c) or c.repair_worker and c.repair_worker.is_alive():raise Refused('coordinator busy')
  if path=='/repair-status' and b=={'command':'end-backup'}:return status(c)
  if path=='/repair-status' and b=={'command':'end-backup','show':True}:return preview(c)
  if path!='/repair' or set(b)!={'command','run','shown'} or b['run']!=c.doc['run']:raise Refused('fixed end-backup command')
  return end(c,b['shown'])
def operator_end(client,run=None):
 """Without the run number it only shows what it would write down, and the whole command. A lost answer is asked for; the same command may be given again."""
 v=client.call('/repair-status',{'command':'end-backup'})
 if not v['to_end']:
  if v['ended'] and run in (None,v['run']):return v
  raise Refused('no copy was begun')
 shown=client.call('/repair-status',{'command':'end-backup','show':True})
 if run is None:return {'nothing_was_done':True,'would_write':shown,'command':command(shown)}
 if run!=shown['run']:raise Refused('this is not the run of the coordinator')
 print(canonical({'writes_down':shown}).decode(),flush=True)
 for last in (False,False,True):
  try:return client.call('/repair',{'command':'end-backup','run':run,'shown':digest(shown)})
  except Refused:
   if last:raise
   time.sleep(2)
   try:v=client.call('/repair-status',{'command':'end-backup'})
   except Refused:continue
   if v['run']==run and v['ended']:return v
