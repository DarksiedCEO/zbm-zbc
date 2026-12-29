"""What is not right although the business is open: a store that fills up, an application that is silent or knows that its store is damaged. The coordinator asks, and the observer tells it every day."""
import time
import advice,twice
from metadata_retirement import read,save
from leftover import there
from owner_wire import Refused,MEMBERS,decode,canonical
from backup_room import START,own,level
NOW=.7 # seconds for the question just before a shutting: a status that waits behind it stays under a second
TIMETABLE='its timetable does not answer; deploy it again first'
UNSURE='THE_SERVICE_CANNOT_COMPARE_ITS_LOG_WITH_THE_LEDGER_TRY_AGAIN_IN_A_FEW_MINUTES' # an outage of this moment
ASK=3600;SOON=600;AGAIN=60;BLIND=36*3600;SILENT=45;HANGS=900;HALF=50;URGENT=80
WORKING='its own scheduled work is under way; try again in a few minutes'
AUDIT='an audit of SEO is under way; try again in a few minutes' # a backup waits for it, but not for ever: then the stop ends it, and SEO records it as interrupted
def silent(states):
 """If the Ledger does not answer, the others may only be waiting for it: it is the one that is named."""
 out=[m for m,v in states.items() if (v.get('application')or{}).get('silent',0)>=SILENT];return ['ledger'] if 'ledger'in out else out
def working(states):
 """As of its last answer; an old one is no reason to wait any longer (unheard)."""
 return [m for m,v in states.items() if (v.get('application')or{}).get('working') and m not in unheard(states)]
def unheard(states):return [m for m,v in states.items() if (v.get('application')or{}).get('unheard',0)>=SILENT]
ROUTE=('finance','legal','compliance') # log_reconcile asks them; SEO needs nobody's word
LOG_ENDS='log-ends.json';SECOND='log-ends-second.json' # the same twice, for without it nobody knows that a volume is an older one
BOTH='NOBODY_CAN_READ_WHAT_WAS_SEEN_ON_THE_VOLUMES'
TORN='ONE_COPY_OF_WHAT_WAS_SEEN_ON_THE_VOLUMES_COULD_NOT_BE_READ'
def fits(v):
 """One wrong row makes the whole copy a bad one."""
 return type(v)is dict and bool(v) and all(m in MEMBERS and type(x)is list and len(x)==4 and all(type(n)is int and n>0 for n in (x[0],*x[2:])) and type(x[1])is str and len(x[1])==64 for m,x in v.items())
def copies(root):return twice.copies(root,(LOG_ENDS,SECOND),fits)
def merged(there_are):
 """-> ({service: [where its last line ended, its sha256, how many lines, when that was first seen]}, [services of which that cannot be read]): per service what the one copy says that is further. How far the log of each of the
 five had come when it was last seen open. No copy at all: nobody was ever seen, a first installation or a new volume of the coordinator. A copy that says nothing, and no good one beside it, is no such thing: of all five it is not known."""
 good=twice.good(there_are)
 return {m:max((v[m] for v in good if m in v),key=lambda x:(x[0],x[3])) for m in MEMBERS if any(m in v for v in good)},list(MEMBERS) if twice.unknown(there_are) else []
def ends(root):return merged(copies(root))
def torn(root):
 """The copy that cannot be read, while the other one can."""
 v=copies(root);return [n for n,x in v.items() if x is False] if any(v.values()) else []
def log_ends(root):return ends(root)[0]
def remember(root,states,now=None,agreed=None):
 """Kept on the volume of the coordinator, at each look, so that a volume of a service that is put back is known to be older (older_volumes). It only goes on: a log that ends before what was seen changes nothing here.
 Two copies, written one after the other, each whole and synced. A bad one is written anew only when each that is known was seen open just now and holds what was seen. -> who is open although it is older."""
 have=copies(root);known,lost=merged(have);seen={m:v['log_end'] for m,v in states.items() if m in MEMBERS and v.get('phase')=='OPEN' and v.get('log_end')}
 behind=[m for m,x in seen.items() if m in known and (x[0]<known[m][0] or x[0]==known[m][0] and x[1]!=known[m][1])]
 new={**known,**{m:[*x,int(time.time() if now is None else now)] for m,x in seen.items() if m not in behind and x!=known.get(m,[])[:3]}}
 whole=not behind and set(lost or new)<=set(seen) and (not lost or agreed is None or agreed()) # what nobody can read is replaced only when all five are seen anew, and agree with the Ledger (older_volumes.agree)
 if new and (whole or not lost):twice.write(root,have,new,whole)
 return behind
MEASURED='last-measured.json'
class Condition:
 def __init__(self,c):
  """first: since when a service has not been measured; silent: since when nobody knows whether it would start again. Both outlive this program, or one that is started anew each day would never tell it."""
  self.c=c;self.sizes={};self.known={};self.silent={};self.good={};self.tried={};self.first={};self.kept=None
  root=getattr(c,'root',None)
  try:
   v=decode(read(root/MEASURED)) if root is not None and there(root/MEASURED) else {}
   if all(type(v[k])is dict and all(type(t)is int for t in v[k].values()) for k in v) and set(v)=={'first','silent'}:self.first,self.silent=v['first'],v['silent']
  except (Refused,OSError,ValueError,TypeError):pass # then it counts from now
 def keep(self):
  now={'first':self.first,'silent':self.silent}
  if self.c.root is not None and now!=self.kept:save(self.c.root/MEASURED,now);self.kept=decode(canonical(now))
 def measure(self,now):
  """Every hour, each service. One that does not answer is asked again after a minute."""
  for m in (*MEMBERS,'coordinator'):
   self.first.setdefault(m,now)
   if 0<=now-self.good.get(m,-ASK-1)<ASK or 0<=now-self.tried.get(m,-AGAIN-1)<AGAIN:continue
   self.tried[m]=now
   try:
    said={'size':{**own(self.c.root),**getattr(self.c,'rows',{})}} if m=='coordinator' else self.c.clients[m].call('/status',{'member':m,'boot':'discover','inspect':'size'});v=said['size']
    if type(v)is not dict or not v or any(type(x)is not list or len(x)!=2 or any(type(n)is not int or n<0 for n in x) for x in v.values()):raise Refused('size answer')
    self.sizes[m]=v;self.good[m]=self.first[m]=now
    if m in ROUTE:
     a=said.get('again')
     if said.get('asked')is False:self.known.pop(m,None);self.good[m]=now-ASK+AGAIN;continue # shut: nobody asked it, and an old answer is none
     if a and a['word']==UNSURE:self.silent.setdefault(m,now);self.good[m]=now-ASK+SOON # no answer: what was known still stands, and it is asked again soon
     else:self.silent.pop(m,None);self.known[m]={'at':now,'boot':said.get('boot'),'again':a}
   except (Refused,KeyError,TypeError,OSError):pass
  try:self.keep()
  except (Refused,OSError):pass # it goes on counting in memory; that nothing can be written is told as such
 def would(self):
  """Before somebody deploys, for each that can say it: what its last real answer was, and when. No answer is never taken for a good one."""
  out={}
  for m in ROUTE:
   k=self.known.get(m);a=k and k['again']
   out[m]={'says':'WOULD_NOT_START_AGAIN' if a else 'COULD_NOT_BE_ASKED' if m in self.silent else 'WOULD_START_AGAIN' if k else 'NOBODY_HAS_ASKED_YET','last_answer':time.strftime('%Y-%m-%d %H:%M UTC',time.gmtime(k['at'])) if k else None,**({'approve':a['approve'],'first':advice.CONTRADICTS if a['approve']is None else advice.void(m,a['approve'],a['events'])} if a else {})}
  return out
 def notices(self,states,now):
  out=[]
  def add(word,m,what=None,used=0,limit=0):out.append({'word':word,'member':m,'what':what,'used':used,'limit':limit})
  for m,v in states.items():
   says=v.get('application')or{}
   if says.get('bad'):add('APPLICATION_SAYS_ITS_STORE_IS_DAMAGED',m)
   if says.get('silent',0)>=HANGS and m in silent(states):add('APPLICATION_DOES_NOT_ANSWER',m)
  for m,k in list(self.known.items()):
   if k['boot']and (states.get(m)or{}).get('boot')not in (None,k['boot']):del self.known[m];self.good.pop(m,None);self.tried.pop(m,None) # it was started again since: that was the answer, and it is asked anew
   elif k['again']:add('WOULD_NOT_START_AGAIN',m,k['again']['approve'],k['again']['events'])
  for m,sizes in self.sizes.items():
   for start in (False,True):
    n=level(m,{k:x for k,x in sizes.items() if (k in START)==start},start)
    if n:out.append(n)
  for m in (*MEMBERS,'coordinator'):
   if now-self.first.get(m,now)>=BLIND:add('STORAGE_NOT_MEASURED',m)
  for m,since in self.silent.items():
   if now-since>=BLIND:add('NOBODY_KNOWS_WHETHER_IT_WOULD_START_AGAIN',m)
  return out
