"""How full a service is for its backup: one list of numbers for the look before a backup and for the daily mail, so that the two never differ.

Reading only, by size alone, and answered over every limit too. used above limit: the backup is refused."""
import os
from owner_wire import Refused
from cold_capture import sizes,SOURCE_FILES
from gate3_guardrails import disk_bytes
from member_limits import limits
from capacity_policy import capture_bytes
from quota_capture import ENTRIES,RESERVE
READY=35;CHECK=30;START=('seconds to start','seconds to check','bytes that every service reads at its start') # not a matter of the backup
ROOM=16384 # between the look and the seal the application still writes for some seconds: the look keeps this much below the true limit, which the seal keeps
def room(o):
 from incident_archive import CONTROL_BYTES,CONTROL_ENTRIES,CONTROL_HEADROOM
 p=limits(o.member);size,n=sizes(o.source);backup=o.layout.backup;need=size+ROOM+65536+p['repository']+p['control_reserve']
 copies=disk_bytes(backup) if backup.is_dir() else 0;kept=sum(1 for _ in backup.rglob('*')) if backup.is_dir() else 0
 fs=os.statvfs(o.root);control=[x.lstat().st_size for x in o.root.rglob('*')]
 out={'bytes':[size,p['source']-ROOM],'files':[n,SOURCE_FILES],'copies':[copies,max(0,capture_bytes(o.member)-need)],'free space':[max(need+RESERVE,CONTROL_HEADROOM),fs.f_bavail*fs.f_frsize],
  'free files':[1024,fs.f_favail],'entries':[kept+512,ENTRIES],'records':[sum(control),CONTROL_BYTES],'record files':[len(control),CONTROL_ENTRIES]}
 return {**out,**start(o,size)}
def start(o,size):
 """What the next start needs, whatever becomes of a backup. The seconds are those of the last start."""
 from dependency_relay import MAX_LEDGER
 out={'seconds to start':[int(o.took.get('start',0)+.99),READY],'seconds to check':[int(o.took.get('check',0)+.99),CHECK]}
 if o.member=='ledger':out['bytes that every service reads at its start']=[size*5//4,MAX_LEDGER] # as an answer it is a little longer than its file
 return out
def require(o):
 v={k:x for k,x in room(o).items() if k not in START}
 if any(v[k][0]>v[k][1] for k in ('bytes','files')):raise Refused('store over its backup limit')
 if any(a>b for a,b in v.values()):raise Refused('no room for a backup')
