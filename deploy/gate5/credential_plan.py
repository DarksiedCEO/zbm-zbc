"""Pure custody/preflight proposal. No generation, serialization or apply capability.

Private fields contain sensitive in-memory objects: opaque repr is accidental
logging protection, not isolation from code running in the same Python process.
"""
import hashlib,json,re
from dataclasses import dataclass

class Refused(ValueError):pass
def need(ok):
 if not ok:raise Refused('credential preflight refused')
@dataclass(frozen=True,repr=False)
class Cell:
 presence:str
 custody:str
 _value:object=None
 def __repr__(self):return '<CredentialCell redacted>'
 @classmethod
 def absent(cls):return cls('absent','none')
 @classmethod
 def supplied(cls,value):return cls('present','provided',value)
class Secret:
 __slots__=('_value',)
 def __init__(self,value):self._value=value
 def __repr__(self):return '<Credential redacted>'
class Plan:
 __slots__=('_deltas','_generation','_urls')
 def __init__(self,deltas,generation,urls):self._deltas=deltas;self._generation=tuple(generation);self._urls=dict(urls)
 def __repr__(self):return '<CredentialPlan HOLD; values redacted; no apply capability>'
 def summary(self):
  return {'state':'HOLD_GENERATION_REQUIRED' if self._generation else 'HOLD_NO_WRITER',
          'generation_needed':tuple('.'.join(k) for k in self._generation),
          'proposed_names':tuple('.'.join(k) for k in sorted(self._deltas)),
          'url_reference_names':tuple('.'.join(k) for k in sorted(self._urls))}
 def __reduce_ex__(self,protocol):raise TypeError('credential plan serialization refused')

GENERATED={('legal','LEGAL_LINK_TAG_KEY'),('legal','LEGAL_COMPLIANCE_CALLER_TOKEN'),('finance','FIN_COMPLIANCE_CALLER_TOKEN'),('seo','SEO_COMPLIANCE_CALLER_TOKEN'),('compliance','COMPLIANCE_SERVICE_TOKEN'),('compliance','COMPLIANCE_ANDRE_APPROVAL_TOKEN'),('compliance','COMPLIANCE_ONBOARDING_CALLER_TOKEN'),('compliance','COMPLIANCE_LEGAL_CALLER_TOKEN'),('compliance','LEDGER_SERVICE_TOKEN'),('client-portal','PORTAL_LEGAL_CALLER_TOKEN'),('client-portal','PORTAL_EVIDENCE_KEY'),('coordinator','BACKUP_COORD_TOKEN')}
DIRECT={
 ('legal','LEGAL_SERVICE_TOKEN'):(('finance','FIN_LEGAL_TOKEN'),('compliance','COMPLIANCE_LEGAL_TOKEN'),('client-portal','PORTAL_LEGAL_SERVICE_TOKEN')),
 ('finance','FIN_SERVICE_TOKEN'):(('seo','SEO_FINANCE_TOKEN'),('stripe-gateway','STRIPE_GATEWAY_FINANCE_TOKEN')),
 ('compliance','COMPLIANCE_SERVICE_TOKEN'):(('legal','LEGAL_COMPLIANCE_TOKEN'),('finance','FIN_COMPLIANCE_TOKEN'),('seo','SEO_COMPLIANCE_TOKEN')),
 ('legal','LEGAL_LINK_TAG_KEY'):(('client-portal','PORTAL_LINK_TAG_KEY'),),
 ('detection','ZBM_SERVICE_TOKEN'):(('orchestrator','DETECTION_SERVICE_TOKEN'),)}
CALLERS={
 ('finance','FIN_CALLER_TOKENS'):{'rail_gateway':('stripe-gateway','STRIPE_GATEWAY_CALLER_TOKEN'),'seo_02':('seo','SEO_FINANCE_CALLER_TOKEN'),'onboarding':('finance','FIN_ONBOARDING_CALLER_TOKEN')},
 ('compliance','COMPLIANCE_CALLER_TOKENS'):{'onboarding':('compliance','COMPLIANCE_ONBOARDING_CALLER_TOKEN'),'finance_31':('finance','FIN_COMPLIANCE_CALLER_TOKEN'),'legal_37':('legal','LEGAL_COMPLIANCE_CALLER_TOKEN'),'seo_02':('seo','SEO_COMPLIANCE_CALLER_TOKEN')},
 ('legal','LEGAL_CALLER_TOKENS'):{'finance_31':('finance','FIN_LEGAL_CALLER_TOKEN'),'onboarding':('legal','LEGAL_ONBOARDING_CALLER_TOKEN'),'compliance_38':('compliance','COMPLIANCE_LEGAL_CALLER_TOKEN'),'client_portal':('client-portal','PORTAL_LEGAL_CALLER_TOKEN')},
 ('seo','SEO_CALLER_TOKENS'):{}}
OWNERS=('ledger','legal','compliance','finance','seo')
for name in ('BACKUP_RESTIC_PASSWORD','BACKUP_B2_KEY_ID','BACKUP_B2_APPLICATION_KEY'):
 DIRECT[('coordinator',name)]=tuple((s,name) for s in OWNERS)
DIRECT[('coordinator','BACKUP_COORD_TOKEN')]=tuple((s,'BACKUP_COORD_TOKEN') for s in (*OWNERS,'observer','backup-trigger'))
LEDGER={('finance','LEDGER_SERVICE_TOKEN'):('finance-py','finance'),('legal','LEDGER_SERVICE_TOKEN'):('legal-py','legal'),('seo','LEDGER_SERVICE_TOKEN'):('seo-py','seo'),('orchestrator','LEDGER_SERVICE_TOKEN'):('orchestrator-go','revenue_recovery'),('detection','DETECTION_LEDGER_TOKEN'):('detection-py','rr_store'),('compliance','LEDGER_SERVICE_TOKEN'):('compliance-py','compliance')}
LEDGER_MAP=('ledger','LEDGER_CALLERS')
FORBIDDEN={('backup-trigger',n) for n in ('BACKUP_RESTIC_PASSWORD','BACKUP_B2_KEY_ID','BACKUP_B2_APPLICATION_KEY','BACKUP_RESEND_API_KEY','BACKUP_RECOVERY_STRIPE_KEY','FIN_SERVICE_TOKEN','FIN_RAIL_GATEWAY_CALLER_TOKEN')}
FORBIDDEN|={('observer',n) for n in ('BACKUP_RESTIC_PASSWORD','BACKUP_B2_KEY_ID','BACKUP_B2_APPLICATION_KEY','BACKUP_RECOVERY_STRIPE_KEY')}
FORBIDDEN|={('coordinator',n) for n in ('BACKUP_RECOVERY_STRIPE_KEY','FIN_SERVICE_TOKEN','FIN_RAIL_GATEWAY_CALLER_TOKEN','BACKUP_RESEND_API_KEY')}
SINGLE={('observer','BACKUP_RESEND_API_KEY')}
ROLES=GENERATED|set(DIRECT)|set(LEDGER)|SINGLE|{r for m in CALLERS.values() for r in m.values()}
REQUIRED=ROLES|set(CALLERS)|{LEDGER_MAP}|FORBIDDEN|{d for dests in DIRECT.values() for d in dests}
CENTRAL='http://${{coordinator.RAILWAY_PRIVATE_DOMAIN}}:27001'
URLS={('client-portal','PORTAL_LEGAL_URL'):CENTRAL,('stripe-gateway','STRIPE_GATEWAY_FINANCE_URL'):CENTRAL,('orchestrator','LEDGER_SERVICE_URL'):CENTRAL,('detection','DETECTION_LEDGER_URL'):CENTRAL,('detection','DETECTION_COMPLIANCE_URL'):CENTRAL,('stripe-gateway','STRIPE_GATEWAY_FINANCE_PRIVATE_NAME'):'coordinator'}

# Application credential triples require URLs before the owner can rewrite them
# to its fixed authenticated loopback dependency relays.
URLS.update({
 ('legal','LEGAL_COMPLIANCE_URL'):'http://${{compliance.RAILWAY_PRIVATE_DOMAIN}}:27001',
 ('compliance','COMPLIANCE_LEGAL_URL'):'http://${{legal.RAILWAY_PRIVATE_DOMAIN}}:27001',
 ('finance','FIN_COMPLIANCE_URL'):'http://${{compliance.RAILWAY_PRIVATE_DOMAIN}}:27001',
 ('seo','SEO_COMPLIANCE_URL'):'http://${{compliance.RAILWAY_PRIVATE_DOMAIN}}:27001',
})

def text(cell):
 need(type(cell)is Cell)
 if cell.presence=='absent':need(cell.custody=='none' and cell._value is None);return None
 need(cell.presence=='present' and cell.custody=='provided' and type(cell._value)is str and 0<len(cell._value)<=65536)
 return cell._value

def decode(raw):
 def unique(pairs):
  result={}
  for key,value in pairs:need(key not in result);result[key]=value
  return result
 try:value=json.loads(raw,object_pairs_hook=unique)
 except (ValueError,TypeError,RecursionError):raise Refused('credential map refused') from None
 need(type(value)is dict and len(value)<=128);return value

def token(value,role):
 need(type(value)is str and '${{' not in value)
 if role[1] in ('BACKUP_B2_KEY_ID','BACKUP_B2_APPLICATION_KEY','BACKUP_RESEND_API_KEY','BACKUP_RESTIC_PASSWORD'):
  need(1<=len(value)<=4096 and all(33<=ord(c)<=126 for c in value))
  if role[1]=='BACKUP_RESTIC_PASSWORD':need(32<=len(value)<=128)
  if role[1]=='BACKUP_RESEND_API_KEY':need(len(value)>=32)
 else:need(re.fullmatch('[0-9a-f]{64}',value)is not None)
 return value

def grant(caller,department):return {'caller':caller,'departments':[department],'scope':'write'}
def plan(inventory):
 """All required slots explicitly known. Unmentioned application settings untouched.

No generation occurs. Missing eligible roles return zero deltas, requiring a
new complete preflight after future authorized generation supplies their values.
"""
 need(type(inventory)is dict and REQUIRED<=set(inventory))
 need(all(type(k)is tuple and len(k)==2 and all(type(x)is str for x in k) for k in inventory))
 for k in inventory:
  if k[0]=='backup-trigger' and k!=('backup-trigger','BACKUP_COORD_TOKEN'):need(text(inventory[k])is None)
 raw={k:text(inventory[k]) for k in REQUIRED}
 for k in FORBIDDEN:need(raw[k]is None)
 maps={}
 for k in CALLERS:
  if raw[k] is None:need(k==('compliance','COMPLIANCE_CALLER_TOKENS'));maps[k]={}
  else:maps[k]=decode(raw[k])
  for name,value in maps[k].items():
   need(type(name)is str and re.fullmatch('[a-zA-Z0-9_-]{1,128}',name)is not None);token(value,k)
  if k[0]in ('legal','compliance'):need(set(maps[k])<=set(CALLERS[k]))
 need(raw[LEDGER_MAP]is not None);ledger=decode(raw[LEDGER_MAP]);need(bool(ledger));seen=set()
 allowed={caller:department for caller,department in LEDGER.values()}
 for digest,g in ledger.items():
  need(type(digest)is str and re.fullmatch('[0-9a-f]{64}',digest)is not None and type(g)is dict)
  caller=g.get('caller');need(type(caller)is str and caller in allowed and caller not in seen and g==grant(caller,allowed[caller]));seen.add(caller)
 values={};generation=[]
 for role in sorted(ROLES):
  found=[]
  for slot in (role,*DIRECT.get(role,())):
   if raw[slot]is not None:found.append(token(raw[slot],role))
  for mk,bindings in CALLERS.items():
   for name,source in bindings.items():
    if source==role and name in maps[mk]:found.append(token(maps[mk][name],role))
  need(len(set(found))<=1)
  if found:values[role]=found[0]
  elif role in PRESERVE_ONLY:pass  # round 13: absent and not created here; its grant must be absent too (below)
  else:need(role in GENERATED);generation.append(role)
 # Unknown retained Finance/SEO grants participate in credential reuse checks.
 distinct=list(values.values())
 for mk,bindings in CALLERS.items():distinct.extend(v for k,v in maps[mk].items() if k not in bindings)
 need(len(distinct)==len(set(distinct)))
 for role,(caller,department) in LEDGER.items():
  if role not in values:need(caller not in seen);continue
  digest=hashlib.sha256(values[role].encode()).hexdigest()
  expected=grant(caller,department)
  if caller=='compliance-py':
   need((caller not in seen and digest not in ledger) or ledger.get(digest)==expected)
  else:need(ledger.get(digest)==expected)
 # Digest collision against every other logical plaintext role also refuses.
 for role,value in values.items():
  digest=hashlib.sha256(value.encode()).hexdigest()
  if digest in ledger:need(role in LEDGER and ledger[digest]==grant(*LEDGER[role]))
 if generation:return Plan({},sorted(generation),URLS)
 deltas={}
 for role,value in values.items():
  for slot in (role,*DIRECT.get(role,())):
   if raw[slot]is None:deltas[slot]=Secret(value)
 for mk,bindings in CALLERS.items():
  updated=dict(maps[mk]);updated.update({name:values[role] for name,role in bindings.items()})
  if updated!=maps[mk]:deltas[mk]={name:Secret(value) for name,value in updated.items()}
 role=('compliance','LEDGER_SERVICE_TOKEN');digest=hashlib.sha256(values[role].encode()).hexdigest()
 if digest not in ledger:
  updated={k:dict(v,departments=list(v['departments'])) for k,v in ledger.items()};updated[digest]=grant(*LEDGER[role]);deltas[LEDGER_MAP]=updated
 return Plan(deltas,(),URLS)

# Round 13 (D-c, brief item 2 "work out generate-vs-pre-exist"): detection's ledger caller is PRESERVED when it exists
# and never created by Gate 5. provisioning_inventory.md lists it among the existing individual Ledger credentials
# whose grants Gate 5 preserves; it is created only by railway.md "Revenue Recovery: connecting a real store" (steps 6
# and 7: token, then the detection-py grant through devtools/ledger_callers.py). Production (Dec 22 pull) has no such
# name. Absent: nothing is written for it and a detection-py grant without its token refuses (the LEDGER loop).
PRESERVE_ONLY=frozenset({('detection','DETECTION_LEDGER_TOKEN')})

# Round 13 (Andre 05:39 PT "Fix all issues with the absolute best fix"; coordinator chose option A): the four backup and
# alert credentials are OPERATOR-ENTERED. When no slot of the role (itself or a direct copy) exists, the writer asks for
# the value with hidden Terminal input (typed from the password manager, twice), checks its format with token() (as
# for an existing value: printable ASCII, restic 32-128 characters, Resend at least 32) and creates the names. Their
# absence before the writer is the only absence of a non-generated role that names_precheck accepts; plan() itself is
# unchanged (an operator-entered role still absent at plan() refuses).
OPERATOR_ENTERED=frozenset({('coordinator','BACKUP_RESTIC_PASSWORD'),('coordinator','BACKUP_B2_KEY_ID'),('coordinator','BACKUP_B2_APPLICATION_KEY'),('observer','BACKUP_RESEND_API_KEY')})

def slots(role):return {role,*DIRECT.get(role,())}

def operator_entry(names):
 """The operator-entered roles with no present slot in {service: [names]}: the writer asks for exactly these."""
 have={(s,n) for s,ns in names.items() for n in ns}
 return sorted(r for r in OPERATOR_ENTERED if not (slots(r)&have))

def names_precheck(names):
 """Round 13 (rt-nemesis unowned-surface:3202): the refusals plan() and the writer make that NAMES alone decide,
 checked on {service: [variable names]} before anything is consumed. Returns problem labels (empty: no names-level
 refusal; values are still checked by the writer). forbidden:<s.n> a FORBIDDEN name present; trigger-extra:<n> a
 backup-trigger name other than RAILWAY_*/BACKUP_COORD_TOKEN/BACKUP_LAUNCH_ENABLED; map-missing:<s.n> a caller map
 (other than COMPLIANCE_CALLER_TOKENS) or LEDGER_CALLERS absent; missing:<s.n> a role that is not generated and has
 no present slot (itself or a direct copy) and is no source of a present caller map, EXCEPT the four OPERATOR_ENTERED
 roles (the writer asks for them; round 13 option A) and the PRESERVE_ONLY role (absent is allowed; round 13 D-c).
 Names cannot show a detection-py grant left without its token: plan() refuses that in the writer."""
 have={(s,n) for s,ns in names.items() for n in ns}
 out=[]
 out+=['forbidden:'+'.'.join(k) for k in sorted(FORBIDDEN&have)]
 out+=['trigger-extra:'+n for s,n in sorted(have) if s=='backup-trigger' and not (n.startswith('RAILWAY_') or n in ('BACKUP_COORD_TOKEN','BACKUP_LAUNCH_ENABLED'))]
 out+=['map-missing:'+'.'.join(k) for k in sorted(set(CALLERS)|{LEDGER_MAP}) if k not in have and k!=('compliance','COMPLIANCE_CALLER_TOKENS')]
 for role in sorted(ROLES):
  if role in GENERATED or role in OPERATOR_ENTERED or role in PRESERVE_ONLY:continue
  in_map=any(source==role and mk in have for mk,b in CALLERS.items() for source in b.values())
  if not (slots(role)&have) and not in_map:out.append('missing:'+'.'.join(role))
 return out

def role_of(slot):
 """Round 14: the logical role a slot holds: a DIRECT copy holds its source role's value; any other slot is itself."""
 for role,dests in DIRECT.items():
  if slot in dests:return role
 return slot

def check_entry(slot,value):
 """Round 14 (brief item 3): the format a hidden entry for `slot` must have, checked at the prompt: a caller map is a
 JSON map of names to tokens; LEDGER_CALLERS a JSON map of sha256 digests to known grants; anything else a token of
 its role (token()). Raises Refused; never shows the value."""
 need(type(value)is str and 0<len(value)<=65536)
 if slot in CALLERS:
  m=decode(value)
  for name,v in m.items():need(type(name)is str and re.fullmatch('[a-zA-Z0-9_-]{1,128}',name)is not None);token(v,slot)
 elif slot==LEDGER_MAP:
  allowed={caller:department for caller,department in LEDGER.values()}
  for digest,g in decode(value).items():
   need(type(digest)is str and re.fullmatch('[0-9a-f]{64}',digest)is not None and type(g)is dict)
   need(g.get('caller') in allowed and g==grant(g['caller'],allowed[g['caller']]))
 else:token(value,slot)
 return value
