"""What an application prints, bounded while it is written: a long log is never a doubt and never fills the volume.

A thread reads the application's pipe to its end. The lines by which it proves that it is ready or ended cleanly are kept in memory, and only
if they begin a line: a text inside a request line proves nothing. All text goes to child-<n>.log, which is turned over into child-<n>.old.log
at 128 KB. A volume that is full costs text, never the application."""
import re,threading,os
from pathlib import Path
from owner_wire import Refused
PART=131072;LINE=16384;MARKS=16;KEPT=3
# The supervisor's own question every 15 s would push an application's error out of these files within a day.
ASKED=re.compile(rb'.{0,200}?127\.0\.0\.1:[0-9]{1,5} - "GET (/health|/seo/v1/status|/seo/v1/pricing|/ledger/verify) HTTP/1\.[01]" 200')
MARK=re.compile(rb'ledger-rust: (INSTANCE|CLEAN_SHUTDOWN) |PYTHON_(CLEAN_SHUTDOWN|NATIVE_READY) ')
def prune(root,keep=KEPT):
 """The logs of the last few applications stay; older ones go by name."""
 files=[p for p in Path(root).iterdir() if re.fullmatch(r'child-[1-9][0-9]{0,9}(\.old)?\.log',p.name) and p.is_file() and not p.is_symlink()]
 for p in sorted(files,key=lambda p:p.stat().st_mtime_ns,reverse=True)[2*keep:]:p.unlink(missing_ok=True)
class ChildLog:
 def __init__(self,path):
  self.path=Path(path);prune(self.path.parent);self.path.with_suffix('.old.log').unlink(missing_ok=True)
  self.file=open(self.path,'wb',buffering=0);self.lock=threading.Lock();self.marks=[];self.line=b'';self.long=False;self.size=0;self.rest=b''
  self.read,self.write=os.pipe();self.thread=None
 def started(self):
  """The application holds its own end now."""
  os.close(self.write);self.write=None
  self.thread=threading.Thread(target=self.pump,name='application-log',daemon=True);self.thread.start()
 def pump(self):
  try:
   while data:=os.read(self.read,65536):
    self.look(data)
    try:self.keep(data)
    except (OSError,ValueError):pass
  except OSError:pass
  try:self.write_out(self.rest)
  except (OSError,ValueError):pass
 def look(self,data):
  for i,part in enumerate(data.split(b'\n')):
   if i:self.end()
   if len(self.line)+len(part)>LINE:self.long=True;self.line=self.line[:64] # keeps nothing of it
   elif not self.long:self.line+=part
 def end(self):
  if not self.long and MARK.match(self.line):
   with self.lock:
    if len(self.marks)<MARKS:self.marks.append(self.line.decode('utf-8','replace')) # more than one of a kind is refused by the reader anyway
  self.line=b'';self.long=False
 def keep(self,data):
  data=self.rest+data;i=data.rfind(b'\n')+1;self.rest=data[i:]
  if len(self.rest)>1024:i=len(data);self.rest=b''
  self.write_out(b'\n'.join(x for x in data[:i].split(b'\n') if len(x)>512 or not ASKED.match(x)))
 def write_out(self,data):
  if not data:return
  if self.size+len(data)>PART:
   self.file.close();os.replace(self.path,self.path.with_suffix('.old.log'));self.file=open(self.path,'wb',buffering=0);self.size=0
  self.file.write(data);self.size+=len(data)
 def proof(self):
  """The lines that prove something, as they came."""
  with self.lock:return ''.join(x+'\n' for x in self.marks)
 def finish(self,seconds=10):
  """After the application has ended: everything it wrote is read."""
  if self.thread is not None:
   self.thread.join(seconds)
   if self.thread.is_alive():raise Refused('owned process group survives')
 def close(self):
  """Also after a failure; nothing here may raise."""
  for fd in (self.write,None if self.thread is not None and self.thread.is_alive() else self.read):
   if fd is not None:
    try:os.close(fd)
    except OSError:pass
  self.write=self.read=None
  try:self.file.close()
  except OSError:pass
