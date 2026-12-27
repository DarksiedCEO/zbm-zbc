"""Narrow retired-owner reboot eligibility, before any shutdown or boot rewrite."""
import copy,hashlib
from owner_wire import Refused,canonical,MEMBERS
from metadata_retirement import read

def eligible_open(journal,member,boots,last_success,by,bases,known=None,ended=False,named=None):
 """For a rearm that may be repeated (by a person, or by the coordinator itself): idle as below, or open since a first start with nothing under way.
 The file proves itself whose it is: the boot that run.json names, this one, or `rearm_base`, which a reopening that broke off wrote into it:
 the digest of the very run.json that still counts. However many broke off, nobody has to remember their boots.
 A person may also take one whose opening or whose backup broke off (given_up.py): every store is checked in full before anything opens."""
 from left_in_order import idle
 from given_up import COPY
 if type(journal)is not dict or journal.get('member')!=member or journal.get('boot')not in boots and (journal.get('rearm_base')is None or journal['rearm_base']not in bases) or journal.get('last_success')not in (known or [last_success]) or by!='PERSON' and journal.get('retired_resolution_sha256'):raise Refused('idle retired journal required')
 # Both sides wrote the name of their last reopening. A volume from before it knows another one, whatever its boot says; one that a later reopening broke off names this run.json.
 if named and journal.get('rearm_identity')!=named and journal.get('rearm_base')not in bases:raise Refused('the volume is not of the last reopening; contact the coordinator of this project first')
 recovery=journal.get('last_recovery')
 if recovery and journal.get('run')is not None and (by!='PERSON' or journal['run']==recovery.get('proof',{}).get('run')):raise Refused('a recovered run is not begun again')
 if by=='PERSON' and not ended and any(v.get('action')in COPY for v in (journal.get('operations')or{}).values()):raise Refused('the volumes do not fit together; contact the coordinator of this project first') # the coordinator's file would have named the command: it is older than this backup
 if by!='PERSON' and not idle(journal):raise Refused('idle retired journal required')
 return hashlib.sha256(canonical(journal)).hexdigest()
def intent_open(old,boots,by,number,same=None):
 """same: the base that the files of ALL five owners name. If it is not this run.json, this one is older than their last reopening (a volume that was put back):
 a person may go on from here, with a run number that was never used. Whoever stands alone with an older or newer file is refused."""
 from left_in_order import IDLE
 import given_up
 plain=given_up.idle(old) and all(v.get('body',{}).get('action')in IDLE and v.get('phase')=='DONE' for v in old['receipts'].values())
 if not plain and (by!='PERSON' or old['phase']not in given_up.PHASES):raise Refused('only idle advanced coordinator may rearm')
 if given_up.to_end(old):raise Refused(given_up.FIRST)
 if by=='ITSELF' and boots==old['boots']:raise Refused('no owner restart')
 known,good=given_up.successes(old)
 v={'schema':'reopen-v1','by':by,'number':number,'run':old['run'],'old_boots':old['boots'],'boots':boots,'last_success':good,'known_successes':known,'ended':given_up.ended(old),'named':old.get('rearm_identity'),'original_sha256':hashlib.sha256(canonical(old)).hexdigest()}
 v['bases']=[v['original_sha256']]+([same] if by=='PERSON' and same else [])
 # A run that was used gets a new number, or an old receipt would be taken for a new one.
 v['next_run']='cold-'+hashlib.sha256(canonical(v)).hexdigest()[:32] if old['receipts'] or not plain or by=='PERSON' else old['run']
 v['identity']=hashlib.sha256(canonical(v)).hexdigest();return v
def eligible(journal,member,old_boot,last_success):
 if type(journal)is not dict or journal.get('member')!=member or journal.get('boot')!=old_boot or journal.get('run')is not None or journal.get('operations')!={} or journal.get('last_success')!=last_success:raise Refused('idle retired journal required')
 if not last_success or set(last_success)!={'run','catalog_sha256','catalog_snapshot'}:raise Refused('last good catalog required')
 last=journal.get('last_retirement')
 if not last or last['record']['phase']!='DONE' or last['record']['action']!='retire' or last['record']['receipt']['result']!=last_success:raise Refused('exact completed retirement required')
 if journal.get('retired_resolution_sha256'):raise Refused('unarchived repair overlay')
 return hashlib.sha256(canonical(journal)).hexdigest()

def intent(old,boots):
 if old.get('phase')!='OPEN' or old.get('receipts')!={} or old.get('seals')!={} or old.get('barrier')is not None or not old.get('last_success') or old.get('schedule') is not None:raise Refused('only idle advanced coordinator may rearm')
 if set(boots)!=set(MEMBERS) or set(old.get('boots',{}))!=set(MEMBERS):raise Refused('full roster required')
 for b in list(boots.values())+list(old['boots'].values()):
  if type(b)is not str or len(b)!=32 or any(c not in '0123456789abcdef' for c in b):raise Refused('boot identity')
 if boots==old['boots']:raise Refused('no owner restart')
 v={'schema':'idle-rearm-v1','run':old['run'],'old_boots':old['boots'],'boots':boots,'last_success':old['last_success'],'original_sha256':hashlib.sha256(canonical(old)).hexdigest()}
 v['identity']=hashlib.sha256(canonical(v)).hexdigest();return v

def current_journal(o,permission):
 j=o.journal
 if __import__('owner_wire').decode(read(j.path,524288))!=j.doc:raise Refused('journal disk mismatch')
 m=o.member
 if permission.get('schema')=='reopen-v1':return eligible_open(j.doc,m,{permission['old_boots'].get(m),o.boot},permission['last_success'],permission['by'],permission['bases'],permission['known_successes'],permission['ended'],permission.get('named'))
 return eligible(j.doc,o.member,permission['old_boots'][o.member],permission['last_success'])
