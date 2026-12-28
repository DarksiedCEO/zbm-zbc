"""One bounded nonsecret recovery trigger; the persistent service owns ingress."""
import hashlib,re,time
from owner_wire import Refused,canonical,decode,lost,again
from packaged_restore import selection,scope_fits
from under_way import RECOVERY as WHOLE,SILENCE

def request_from_text(raw):
 if type(raw)is not str or not 1<=len(raw.encode())<=16384:raise Refused('bounded recovery selection required')
 request=decode(raw.encode())
 if type(request)is not dict or set(request)!={'kind','selection','scope'} or request['kind']!='recover':raise Refused('fixed recovery selection')
 selection(request['selection'])
 if not scope_fits(request['scope']):raise Refused('fixed recovery scope')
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

def ask(client,words,*,sleep=time.sleep):
 """report | check | yes <what the last check names>. The report is whole or none."""
 if words[0]=='yes':return again(lambda:client.call('/submit',{'kind':'recovery_yes','yes_to':words[1]}))
 part=lambda n:again(lambda:client.call('/status',{'kind':'recovery_report','part':n}))
 if words[0]=='check':
  again(lambda:client.call('/submit',{'kind':'recovery_check'}));end=time.monotonic()+4*SILENCE
  while (part(0)['check'] or {}).get('state')=='RUNNING':
   if time.monotonic()>end:raise Refused('the comparison does not end; ask again later')
   sleep(2)
 for _ in range(3): # it may be written anew while it is read
  rows=[part(0)]
  while len(rows)<rows[0]['parts']:rows.append(part(len(rows)))
  if len({r['sha256'] for r in rows})==1:
   first=rows[0];return {**{k:first[k] for k in ('held','check','yes_to','next')},'report':decode(''.join(r['text'] for r in rows).encode())}
 raise Refused('the report changed while it was read; ask again')
