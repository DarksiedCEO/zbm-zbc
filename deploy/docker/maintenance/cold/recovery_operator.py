"""One bounded nonsecret recovery trigger; the persistent service owns ingress."""
import hashlib,re,time
from owner_wire import Refused,canonical,decode,lost,again
from packaged_restore import selection
from under_way import RECOVERY as WHOLE,SILENCE

def request_from_text(raw):
 if type(raw)is not str or not 1<=len(raw.encode())<=16384:raise Refused('bounded recovery selection required')
 request=decode(raw.encode())
 if type(request)is not dict or set(request)!={'kind','selection','scope'} or request['kind']!='recover':raise Refused('fixed recovery selection')
 selection(request['selection'])
 scope=request['scope'];fields={'account','invoice','client','session','payment_intent','acceptance','tenant','audit','mode'}
 if type(scope)is not dict or set(scope)!=fields or any(type(v)is not str or not re.fullmatch('[A-Za-z0-9_-]{1,128}',v) for v in scope.values()) or scope['mode']not in ('TEST','LIVE'):raise Refused('fixed recovery scope')
 return request

def wait_result(client,request,*,clock=time.monotonic,sleep=time.sleep):
 digest=hashlib.sha256(canonical(request)).hexdigest();end=clock()+WHOLE
 no=None
 try:again(lambda:client.call('/submit',request),SILENCE) # it begins once; the same request again only hears how it stands
 except Refused as exc:no=None if lost(exc) else exc
 while clock()<end:
  try:value=client.call('/status',{'kind':'recovery_status'})
  except Refused as exc:
   if not lost(exc):raise
   sleep(2);continue
  if type(value)is dict and value.get('state')=='NO_RECOVERY_HERE':exc=Refused('no recovery can begin here');exc.status=value;raise exc
  if type(value)is not dict or set(value)!={'state','request_sha256','why','tries','command'}:raise Refused('recovery response identity')
  if value['request_sha256']!=digest or no and value['state']not in ('CHECKS','RUNNING','OPEN'):exc=no or Refused('recovery response identity');exc.status=value;raise exc # refused, and why: value says how it stands
  if value['state']=='OPEN':return value
  if value['state']not in ('RUNNING','CHECKS'):exc=Refused('recovery closed or unresolved');exc.status=value;raise exc # WAIT: nothing was opened, and the same request may be given again; REOPEN: everything is proved, and command opens the rest
  sleep(2)
 raise Refused('recovery operator deadline; persistent service remains authoritative')
