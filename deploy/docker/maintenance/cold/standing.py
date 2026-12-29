"""How the coordinator (or the recovery service in its place) stands, said to the observer at every change and once a minute.

It is information and no authority. Every start asks for a number of its own and counts its reports: a lost, late, repeated or older one
changes nothing, and a new start replaces the old one whatever the clocks say."""
from owner_wire import MAX_REQUEST,Refused,canonical
HEARTBEAT=60
def fits(value):
 """The whole report has to go through the wire, or the trouble itself is not heard. What gives way are the names of held invoices, from the longest list and from its end; ``used`` still says how many there are."""
 value={**value,'notices':[dict(n) for n in value['notices']]}
 while len(canonical(value))>MAX_REQUEST-300: # its own three fields stand around it
  named=[n for n in value['notices'] if ',fin-inv-' in str(n['what'])]
  if not named:value['notices'].pop();continue
  n=max(named,key=lambda n:len(n['what']));n['what']=n['what'].rpartition(',')[0]
 return value
class Standing:
 def __init__(self,observer):self.observer=observer;self.number=None;self.count=0;self.told=None;self.at=None
 def say(self,value,now):
  if self.number is not None and value==self.told and 0<=now-self.at<HEARTBEAT:return
  self.told=None;whole=fits(value)
  try:
   if self.number is None:self.number=self.observer.call('/submit',{'action':'state-begin'})['start'];self.count=0
   self.count+=1
   if self.observer.call('/submit',{'action':'state','start':self.number,'count':self.count,**whole})!={'heard':True}:self.number=None;return # said again at the next look
   self.told=value;self.at=now
  except (Refused,KeyError,TypeError):pass
