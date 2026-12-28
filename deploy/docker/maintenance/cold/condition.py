"""What is not right although the business is open: a store that fills up, an application that is silent or knows that its store is damaged. The coordinator asks, and the observer tells it every day."""
import time
from owner_wire import Refused,MEMBERS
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
class Condition:
 def __init__(self,c):self.c=c;self.sizes={};self.known={};self.silent={};self.good={};self.tried={};self.first={}
 def measure(self,now):
  """Every hour, each service. One that does not answer is asked again after a minute."""
  for m in (*MEMBERS,'coordinator'):
   self.first.setdefault(m,now)
   if 0<=now-self.good.get(m,-ASK-1)<ASK or 0<=now-self.tried.get(m,-AGAIN-1)<AGAIN:continue
   self.tried[m]=now
   try:
    said={'size':{**own(self.c.root),**getattr(self.c,'rows',{})}} if m=='coordinator' else self.c.clients[m].call('/status',{'member':m,'boot':'discover','inspect':'size'});v=said['size']
    if type(v)is not dict or not v or any(type(x)is not list or len(x)!=2 or any(type(n)is not int or n<0 for n in x) for x in v.values()):raise Refused('size answer')
    self.sizes[m]=v;self.good[m]=now
    if m in ROUTE:
     a=said.get('again')
     if a and a['word']==UNSURE:self.silent[m]=now;self.good[m]=now-ASK+SOON # no answer: what was known still stands, and it is asked again soon
     else:self.silent.pop(m,None);self.known[m]={'at':now,'boot':said.get('boot'),'again':a}
   except (Refused,KeyError,TypeError,OSError):pass
 def would(self):
  """Before somebody deploys, for each that can say it: what its last real answer was, and when. No answer is never taken for a good one."""
  out={}
  for m in ROUTE:
   k=self.known.get(m);a=k and k['again']
   out[m]={'says':'WOULD_NOT_START_AGAIN' if a else 'COULD_NOT_BE_ASKED' if m in self.silent else 'WOULD_START_AGAIN' if k else 'NOBODY_HAS_ASKED_YET','last_answer':time.strftime('%Y-%m-%d %H:%M UTC',time.gmtime(k['at'])) if k else None,**({'approve':a['approve']} if a else {})}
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
  for m in MEMBERS:
   if now-self.good.get(m,self.first.get(m,now))>=BLIND:add('STORAGE_NOT_MEASURED',m)
  return out
