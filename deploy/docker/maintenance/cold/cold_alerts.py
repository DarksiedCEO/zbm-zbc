"""What is not right (observer_control, schedule_state) goes to the rule by which a person is told (telling)."""
import threading
from datetime import datetime,timedelta
from owner_wire import Refused
from telling import Teller

class Alerts:
 def __init__(self,control,root,profile,send):
  self.control=control;self.lock=threading.Lock();self.teller=Teller(root,profile,send);control.teller=self.teller
 def tick(self,now):
  if not isinstance(now,datetime) or now.utcoffset()!=timedelta(0):raise Refused('UTC required')
  if not self.lock.acquire(False):raise Refused('alert dispatch already active')
  try:return self.teller.tick(self.control.tick(),now) # the mail goes out while nobody waits for the schedule
  finally:self.lock.release()
