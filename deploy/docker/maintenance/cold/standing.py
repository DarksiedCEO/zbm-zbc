"""How the coordinator (or the recovery service in its place) stands, said to the observer at every change and once a minute.

It is information and no authority. Every start asks for a number of its own and counts its reports: a lost, late, repeated or older one
changes nothing, and a new start replaces the old one whatever the clocks say."""
from owner_wire import Refused
HEARTBEAT=60
class Standing:
 def __init__(self,observer):self.observer=observer;self.number=None;self.count=0;self.told=None;self.at=None
 def say(self,value,now):
  if self.number is not None and value==self.told and 0<=now-self.at<HEARTBEAT:return
  self.told=None
  try:
   if self.number is None:self.number=self.observer.call('/submit',{'action':'state-begin'})['start'];self.count=0
   self.count+=1
   if self.observer.call('/submit',{'action':'state','start':self.number,'count':self.count,**value})!={'heard':True}:self.number=None;return # said again at the next look
   self.told=value;self.at=now
  except (Refused,KeyError,TypeError):pass
