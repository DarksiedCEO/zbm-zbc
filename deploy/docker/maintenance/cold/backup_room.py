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
COPY='seconds to copy' # the slowest step of the last backup on its way to B2, against what it may take; it refuses nothing beforehand
ROOM=16384 # between the look and the seal the application still writes for some seconds: the look keeps this much below the true limit, which the seal keeps
def room(o):
 p=limits(o.member);size,n=sizes(o.source);backup=o.layout.backup;need=size+ROOM+65536+p['repository']+p['control_reserve']
 copies=disk_bytes(backup) if backup.is_dir() else 0;kept=sum(1 for _ in backup.rglob('*')) if backup.is_dir() else 0
 out={'bytes':[size,p['source']-ROOM],'files':[n,SOURCE_FILES],'copies':[copies,max(0,capture_bytes(o.member)-need)],'entries':[kept+512,ENTRIES],**own(o.root)}
 out['free space'][0]=max(need+RESERVE,out['free space'][0])
 if 'copy' in o.took:out[COPY]=o.took['copy']
 return {**out,**start(o,size)}
def own(root):
 """The volume of a control folder: of each service, of the coordinator and of the observer."""
 from incident_archive import CONTROL_BYTES,CONTROL_ENTRIES,CONTROL_HEADROOM
 fs=os.statvfs(root);control=[x.lstat().st_size for x in root.rglob('*')]
 return {'free space':[CONTROL_HEADROOM,fs.f_bavail*fs.f_frsize],'free files':[1024,fs.f_favail],'records':[sum(control),CONTROL_BYTES],'record files':[len(control),CONTROL_ENTRIES]}
def way_back(root):
 """Is there room for a whole backup and for its way back (end-backup, reopen) in this control folder? What the reopening asks for, and what a backup writes until then beside it."""
 spare={'free space':4*1048576,'records':1048576,'record files':32}
 return all(a+spare.get(k,0)<=b for k,(a,b) in own(root).items())
def level(m,rows,start=False):
 """The fullest of these rows, from the half on."""
 from condition import HALF,URGENT
 what,(used,limit)=max(rows.items(),key=lambda x:x[1][0]/max(1,x[1][1]),default=('',(0,1)));percent=100*used//max(1,limit)
 return {'word':'START_AT_RISK' if start else 'STORAGE_URGENT' if percent>=URGENT else 'STORAGE_HALF','member':m,'what':what,'used':used,'limit':limit} if percent>=HALF else None
def start(o,size):
 """What the next start needs, whatever becomes of a backup. The seconds are those of the last start."""
 from dependency_relay import MAX_LEDGER
 out={'seconds to start':[int(o.took.get('start',0)+.99),READY],'seconds to check':[int(o.took.get('check',0)+.99),CHECK]}
 if o.member=='ledger':out['bytes that every service reads at its start']=[size*5//4,MAX_LEDGER] # as an answer it is a little longer than its file
 return out
def require(o):
 v={k:x for k,x in room(o).items() if k not in (*START,COPY)}
 if any(v[k][0]>v[k][1] for k in ('bytes','files')):raise Refused('store over its backup limit')
 if any(a>b for a,b in v.values()):raise Refused('no room for a backup')
