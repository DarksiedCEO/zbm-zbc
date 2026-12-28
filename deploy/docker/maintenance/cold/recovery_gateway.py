"""The entrance while the role recover works: it says that the supervisor lives, and nothing else. Stripe sends its events again by itself."""
import threading,socket
from http.server import BaseHTTPRequestHandler

def server(service,address=('0.0.0.0',27001)):
 from cold_front import Server
 from intake_gateway import handler
 class Handler(BaseHTTPRequestHandler):
  protocol_version='HTTP/1.1'
  def log_message(self,*a):pass
  def setup(self):
   super().setup();self.connection.settimeout(20);sock=self.connection
   def expire():
    try:sock.shutdown(socket.SHUT_RDWR)
    except OSError:pass
    sock.close()
   self.timer=threading.Timer(20,expire);self.timer.daemon=True;self.timer.start()
  def finish(self):
   try:super().finish()
   finally:self.timer.cancel()
  def respond(self,status,body,extra=None):
   self.close_connection=True;self.send_response(status);self.send_header('Content-Length',str(len(body)));self.send_header('Content-Type','application/json');self.send_header('Connection','close');self.send_header('Cache-Control','no-store')
   if status==503:self.send_header('Retry-After','60')
   for k,v in (extra or {}).items():self.send_header(k,v)
   self.end_headers()
   try:self.wfile.write(body)
   except OSError:pass
  def do_GET(self):self.route()
  def do_POST(self):self.route()
  def do_PUT(self):self.route()
  def do_DELETE(self):self.route()
  def route(self):
   if self.command=='GET' and self.path=='/health':return self.respond(200,b'{"supervisor":"alive","business_readiness":"separate"}')
   if service.is_open():return handler(service.co.front).route(self)
   return self.respond(503,b'{"error":"recovery closed"}')
 class BoundedServer(Server):
  def handle_error(self,*a):pass
 return BoundedServer(address,Handler)
