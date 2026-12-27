"""Which of the six volumes is older, decided by one number that only grows; and what an owner lets a reopening do with its control file.

number: in run.json and in every owner's control file; absent means 0. A reopening takes the higher of (the highest that any of the six knows, and one) and the
time in seconds, so that none comes twice, not even after all six were put back. The intention of the reopening is written with it before anything is
touched, each owner takes it in `bind`, run.json takes it last. floor: what all five had when this chain of attempts began."""
import hashlib
from owner_wire import MEMBERS,Refused,canonical,decode
from metadata_retirement import read
OLDER='the volume is not of the last reopening; contact the coordinator of this project first'
FIT='the volumes do not fit together; contact the coordinator of this project first'
COORDINATOR='the volume of the coordinator is older than the services; repair reopen'
def of(doc):
 v=doc.get('number',0)
 if type(v)is not int or not 0<=v<2**60:raise Refused(FIT)
 return v
def floor(doc,last,numbers,by):
 """The lowest number that an owner may have now. It refuses, with the services in exc.member, if one of the volumes is older than the others."""
 low=top=of(doc)
 if last and last['phase']!='DONE' and last['number']>top:low,top=last['floor'],last['number'] # attempts that broke off
 older=[m for m in MEMBERS if numbers[m]<low];known=set(numbers.values())
 if older:exc=Refused(OLDER);exc.member=','.join(older);raise exc
 if max(known)<=top:return low
 if len(known)>1:raise Refused(FIT)
 if by!='PERSON':raise Refused(COORDINATOR)
 return known.pop()
def intent(old,last,states,by,now):
 """What this reopening is, before it is written down."""
 from left_in_order import IDLE
 import given_up
 boots={m:v['boot'] for m,v in states.items()};numbers={m:of(v) for m,v in states.items()}
 plain=given_up.idle(old) and all(v.get('body',{}).get('action')in IDLE and v.get('phase')=='DONE' for v in old['receipts'].values())
 if not plain and (by!='PERSON' or old['phase']not in given_up.PHASES):raise Refused('only idle advanced coordinator may rearm')
 if given_up.to_end(old):raise Refused(given_up.FIRST)
 if by=='ITSELF' and boots==old['boots']:raise Refused('no owner restart')
 low=floor(old,last,numbers,by);known,good=given_up.successes(old)
 v={'schema':'reopen-v2','by':by,'floor':low,'number':max(int(now),1+max(of(old),(last or {}).get('number',0),*numbers.values())),'run':old['run'],'boots':boots,'last_success':good,'known_successes':known,'ended':given_up.ended(old)}
 # A run that was used gets a new number, or an old receipt would be taken for a new one.
 v['next_run']='cold-'+hashlib.sha256(canonical(v)).hexdigest()[:32] if old['receipts'] or not plain or by=='PERSON' else old['run']
 v['identity']=hashlib.sha256(canonical(v)).hexdigest();return v
def current_journal(o,p):
 """The same question at the owner, about its own file on its own disk. A person may also take one whose opening or whose backup broke off (given_up.py): every store is checked in full before anything opens."""
 from left_in_order import idle
 from given_up import COPY
 j=o.journal.doc;by=p['by']
 if decode(read(o.journal.path,524288))!=j:raise Refused('journal disk mismatch')
 if j.get('member')!=o.member or not p['floor']<=of(j)<p['number'] or j.get('last_success')not in p['known_successes'] or by!='PERSON' and j.get('retired_resolution_sha256'):raise Refused(FIT)
 recovery=j.get('last_recovery')
 if recovery and j.get('run')is not None and (by!='PERSON' or j['run']==recovery.get('proof',{}).get('run')):raise Refused('a recovered run is not begun again')
 if by=='PERSON' and not p['ended'] and any(v.get('action')in COPY for v in (j.get('operations')or{}).values()):raise Refused(FIT) # the coordinator's file would have named the command: it is older than this backup
 if by!='PERSON' and not idle(j):raise Refused('idle retired journal required')
