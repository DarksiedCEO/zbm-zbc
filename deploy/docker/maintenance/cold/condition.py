"""What is not right although the business is open: a store that fills up, an application that is silent or knows that its store is damaged, a limit that
differs at one service. The coordinator asks, and the observer tells it every day."""
from owner_wire import Refused,MEMBERS
from capacity_policy import configured,fingerprint
ASK=3600;AGAIN=60;BLIND=36*3600;SILENT=45;HANGS=900;HALF=50;URGENT=80
def silent(states):return [m for m,v in states.items() if (v.get('application')or{}).get('silent',0)>=SILENT]
class Condition:
 def __init__(self,c):self.c=c;self.sizes={};self.good={};self.tried={};self.first={}
 def measure(self,now):
  """Every hour, each service. One that does not answer is asked again after a minute."""
  for m in MEMBERS:
   self.first.setdefault(m,now)
   if 0<=now-self.good.get(m,-ASK-1)<ASK or 0<=now-self.tried.get(m,-AGAIN-1)<AGAIN:continue
   self.tried[m]=now
   try:
    v=self.c.clients[m].call('/status',{'member':m,'boot':'discover','inspect':'size'})['size']
    if type(v)is not dict or not v or any(type(x)is not list or len(x)!=2 or any(type(n)is not int or n<0 for n in x) for x in v.values()):raise Refused('size answer')
    self.sizes[m]=v;self.good[m]=now
   except (Refused,KeyError,TypeError):pass
 def notices(self,states,now):
  out=[]
  def add(word,m,what=None,used=0,limit=0):out.append({'word':word,'member':m,'what':what,'used':used,'limit':limit})
  for m,v in states.items():
   says=v.get('application')or{}
   if says.get('bad'):add('APPLICATION_SAYS_ITS_STORE_IS_DAMAGED',m)
   if says.get('silent',0)>=HANGS:add('APPLICATION_DOES_NOT_ANSWER',m)
   if configured() and v.get('capacity_policy_sha256')!=fingerprint():add('BACKUP_LIMITS_DIFFER',m)
  for m in MEMBERS:
   if m in self.sizes:
    what,(used,limit)=max(self.sizes[m].items(),key=lambda x:x[1][0]/max(1,x[1][1]));percent=100*used//max(1,limit)
    if percent>=HALF:add('STORAGE_URGENT' if percent>=URGENT else 'STORAGE_HALF',m,what,used,limit)
   if now-self.good.get(m,self.first.get(m,now))>=BLIND:add('STORAGE_NOT_MEASURED',m)
  return out
