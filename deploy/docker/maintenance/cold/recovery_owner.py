"""Owner installer for fixed closed recovery reads and signed Finance redelivery.

Uses existing authenticated control paths; no caller-selected URL or app token.
New source proof is available only before native startup, against owned source.
"""
import base64,hashlib,json,re,threading,http.client,socket,time
from owner_wire import Refused,canonical
from metadata_retirement import read
from under_way import SILENCE
CAP=4*1048576;ABSENT='the application does not know it'

def install(o):
 old=o.dispatch;lock=threading.RLock();binding=None;profile=None;results={};past=set() # past: readings whose place a newer one has taken
 def closed(started=True):
  if o.front.opened:raise Refused('public recovery must stay closed')
  if started:
   if o.phase!='VERIFIED_CLOSED' or o.child is None or o.child.poll()is not None:raise Refused('verified current child required')
  elif o.phase!='CLOSED' or o.child is not None:raise Refused('fresh stopped owner required')
 def native(key):
  p=profile
  if key=='finance-log' and o.member=='finance':return read(o.source/'fin_log.jsonl',CAP)
  if key=='audits' and o.member=='seo': # every audit that this store knows, of whatever tenant: a request without an audit is confirmed by nobody else
   tenants=json.loads(ask('/seo/v1/tenants'));out={'tenants':[{k:t[k] for k in ('tenant_id','finance_client_id')} for t in tenants],'audits':[]}
   if any(not re.fullmatch('[A-Za-z0-9_-]{1,128}',str(t['tenant_id'])) for t in tenants):raise Refused('fixed recovery read')
   for t in tenants:out['audits']+=[{k:a[k] for k in ('audit_id','tenant_id','invoice_id','status')} for a in json.loads(ask('/seo/v1/tenants/'+t['tenant_id']+'/audits'))]
   return canonical(out)
  audit='/seo/v1/tenants/'+str(p['tenant'])+'/audits/'+str(p['audit'])
  routes={'ledger':{'ledger':'/ledger/entries'},'finance':{'journal':'/fin/v1/journal/zbm/entries','invoice':'/fin/v1/invoices/'+p['invoice']},'legal':{'acceptance':'/legal/v1/acceptances/'+p['acceptance']},'seo':{'audit':audit,'reports':audit+'/client-reports'} if p['audit'] else {},'compliance':{}}
  path=routes[o.member].get(key)
  if path is None:raise Refused('fixed recovery read')
  return ask(path)
 def ask(path):
  prefix={'ledger':'LEDGER','finance':'FIN','legal':'LEGAL','compliance':'COMPLIANCE','seo':'SEO'}[o.member]
  headers={'Authorization':'Bearer '+o.env[prefix+'_SERVICE_TOKEN'],'X-Andre-Approval-Token':o.env.get(prefix+'_ANDRE_APPROVAL_TOKEN','')}
  if o.member in ('finance','seo'):headers['X-'+prefix+'-Caller-Token']=json.loads(o.env[prefix+'_CALLER_TOKENS'])['onboarding' if o.member=='finance' else 'dashboard']
  c=http.client.HTTPConnection('127.0.0.1',27000,timeout=20);timer=None
  try:
   c.connect();sock=c.sock
   def expire():
    try:sock.shutdown(socket.SHUT_RDWR)
    except OSError:pass
    sock.close()
   timer=threading.Timer(20,expire);timer.start();c.request('GET',path,headers=headers);r=c.getresponse();raw=r.read(CAP+1)
   if r.status==404:raise Refused(ABSENT)
   if r.status!=200 or len(raw)>CAP:raise Refused('native read refused')
   return raw
  finally:
   if timer:timer.cancel()
   c.close()
 def dispatch(path,body):
  nonlocal binding,profile
  if path not in ('/submit','/status') or body.get('action') not in ('recovery-source','recovery-bind','recovery-read'):return old(path,body)
  with lock:
   if body.get('member')!=o.member or body.get('boot')!=o.boot:raise Refused('recovery boot identity')
   if body['action']=='recovery-source':
    if path!='/status':raise Refused('source read path')
    closed(False)
    if set(body)!={'member','boot','action','set_id'} or not re.fullmatch('cold-[0-9a-f]{32}',str(body['set_id'])):raise Refused('source context')
    from cold_capture import source_inventory
    manifest={'member':o.member,'set_id':body['set_id'],'files':source_inventory(o.source,o.member)}
    return {'member':o.member,'boot':o.boot,'set_id':body['set_id'],'manifest_sha256':hashlib.sha256(canonical(manifest)).hexdigest()}
   closed()
   if body['action']=='recovery-bind':
    if path!='/submit':raise Refused('binding write path')
    phase=body.get('phase')
    if profile is not None:
     if phase=='commit' and set(body)=={'member','boot','action','phase'}:return {'state':'BOUND'} # its answer was lost
     raise Refused('recovery already bound')
    if phase=='begin':
     if set(body)!={'member','boot','action','phase','bytes','sha256'} or binding is not None and any(binding[k]!=body[k] for k in ('bytes','sha256')) or type(body['bytes'])is not int or not 1<=body['bytes']<=262144 or not re.fullmatch('[0-9a-f]{64}',str(body['sha256'])):raise Refused('binding shape')
     if binding is None:binding={'raw':bytearray(),'bytes':body['bytes'],'sha256':body['sha256'],'deadline':time.monotonic()+2*SILENCE}
     return {'state':'RECEIVING'}
    if binding is None or time.monotonic()>binding['deadline']:raise Refused('binding expired')
    if phase=='chunk':
     if set(body)!={'member','boot','action','phase','offset','chunk'} or type(body['offset'])is not int or not 0<=body['offset']<=len(binding['raw']) or type(body['chunk'])is not str or len(body['chunk'])>2048:raise Refused('binding chunk')
     raw=base64.b64decode(body['chunk'],validate=True)
     if raw and binding['raw'][body['offset']:body['offset']+len(raw)]==raw:return {'state':'RECEIVING'} # it has it
     if not raw or body['offset']!=len(binding['raw']) or len(binding['raw'])+len(raw)>binding['bytes']:raise Refused('binding bound')
     binding['raw'].extend(raw);return {'state':'RECEIVING'}
    if phase!='commit' or set(body)!={'member','boot','action','phase'} or len(binding['raw'])!=binding['bytes'] or hashlib.sha256(binding['raw']).hexdigest()!=binding['sha256']:raise Refused('binding digest')
    p=json.loads(binding['raw']);fields={'set_id','account','invoice','client','acceptance','tenant','audit','inventory'}
    if type(p)is not dict or set(p)!=fields or not re.fullmatch('cold-[0-9a-f]{32}',str(p['set_id'])):raise Refused('fixed profile')
    if any((type(p[k])is not str or not re.fullmatch('[A-Za-z0-9_-]{1,128}',p[k])) and not (k in ('tenant','audit') and p[k]is None and p['audit']is None) for k in fields-{'inventory'}):raise Refused('fixed profile identities')
    if o.member=='finance' and ((o.env.get('FIN_STRIPE_LIVE','0')=='1') != (p['inventory'].get('mode')=='LIVE')):raise Refused('native configured Stripe mode')
    if o.member=='finance':
     from recovery_event import RecoveryEvents
     gate=RecoveryEvents(o,set_id=p['set_id'],account=p['account'],inventory=p['inventory']);gate.install()
    profile=p;binding=None
    return {'state':'BOUND'}
   if profile is None:raise Refused('unbound recovery')
   key=body.get('key');sample=body.get('sample');identity=(key,sample)
   if type(key)is not str or key not in ('ledger','journal','invoice','finance-log','acceptance','audit','reports','audits') or type(sample)is not int or not 0<=sample<=2:raise Refused('fixed observation')
   if path=='/submit':
    if set(body)!={'member','boot','action','key','sample'}:raise Refused('read schema')
    if identity in results:return {'state':results[identity]['state']}
    if identity in past:return {'state':'PAST'} # it came late, and begins nothing
    for earlier in [i for i,v in results.items() if i[0]==key and v['state']!='PENDING']:results.pop(earlier);past.add(earlier) # one reading of a kind is kept: the last one
    if any(v['state']=='PENDING' for v in results.values()) or sum(len(v.get('raw',b'')) for v in results.values())+CAP>8*1048576:raise Refused('read capacity')
    results[identity]={'state':'PENDING'}
    def work():
     try:
      closed();raw=native(key);closed()
      with lock:results[identity]={'state':'DONE','raw':raw,'sha256':hashlib.sha256(raw).hexdigest()}
     except BaseException as exc:
      with lock:results[identity]={'state':'ABSENT' if str(exc)==ABSENT else 'UNKNOWN'}
    threading.Thread(target=work,name='fixed-recovery-read',daemon=False).start();return {'state':'PENDING'}
   if set(body)!={'member','boot','action','key','sample','offset'} or type(body['offset'])is not int or body['offset']<0 or body['offset']%12288:raise Refused('read status')
   v=results.get(identity)
   if v is None:raise Refused('read absent')
   if v['state']!='DONE':return {'state':v['state']}
   off=body['offset'];raw=v['raw']
   if off>len(raw):raise Refused('read offset')
   return {'state':'DONE','bytes':len(raw),'sha256':v['sha256'],'offset':off,'chunk':base64.b64encode(raw[off:off+12288]).decode()}
 o.dispatch=dispatch
