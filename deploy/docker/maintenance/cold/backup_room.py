"""How full a service is for its backup: one list of numbers for the look before a backup and for the daily mail, so that the two never differ.

Reading only, by size alone, and answered over every limit too. used above limit: the backup is refused."""
import os
from owner_wire import Refused
from cold_capture import sizes,SOURCE_FILES
from gate3_guardrails import disk_bytes
from member_limits import limits
from capacity_policy import capture_bytes
from quota_capture import ENTRIES,RESERVE
ROOM=16384 # between the look and the seal the application still writes for some seconds: the look keeps this much below the true limit, which the seal keeps
def room(o):
 from incident_archive import CONTROL_BYTES,CONTROL_ENTRIES,CONTROL_HEADROOM
 p=limits(o.member);size,n=sizes(o.source);backup=o.layout.backup;need=size+ROOM+65536+p['repository']+p['control_reserve']
 copies=disk_bytes(backup) if backup.is_dir() else 0;kept=sum(1 for _ in backup.rglob('*')) if backup.is_dir() else 0
 fs=os.statvfs(o.root);control=[x.lstat().st_size for x in o.root.rglob('*')]
 return {'bytes':[size,p['source']-ROOM],'files':[n,SOURCE_FILES],'copies':[copies,max(0,capture_bytes(o.member)-need)],'free space':[max(need+RESERVE,CONTROL_HEADROOM),fs.f_bavail*fs.f_frsize],
  'free files':[1024,fs.f_favail],'entries':[kept+512,ENTRIES],'records':[sum(control),CONTROL_BYTES],'record files':[len(control),CONTROL_ENTRIES]}
def require(o):
 v=room(o)
 if any(v[k][0]>v[k][1] for k in ('bytes','files')):raise Refused('store over its backup limit')
 if any(a>b for a,b in v.values()):raise Refused('no room for a backup')
