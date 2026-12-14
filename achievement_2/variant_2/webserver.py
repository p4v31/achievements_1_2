"""A separate HTTP reverse proxy. It contains no number-processing rules."""
import argparse
import http.client
import os
import resource
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit
class NumbersHTTPServer(ThreadingHTTPServer):
    # SocketServer's default backlog (5) is too small for a synchronous burst.
    request_queue_size = 1024

# The application queues requests for the database; wait longer than that queue.
UPSTREAM_TIMEOUT=65

def raise_open_file_limit(target=65536):
    # Containers start with a soft limit of 1024 open files, and every request here
    # holds two of them: the client socket and the socket to the application.
    soft,hard=resource.getrlimit(resource.RLIMIT_NOFILE)
    want=target if hard==resource.RLIM_INFINITY else min(hard,target)
    if soft<want: resource.setrlimit(resource.RLIMIT_NOFILE,(want,hard))

class Proxy(BaseHTTPRequestHandler):
    server_version='NumbersWeb/1.0'
    def setup(self):
        super().setup();self.connection.settimeout(UPSTREAM_TIMEOUT)
    def log_message(self,*args): pass
    def send_data(self,status,data):
        self.send_response(status)
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers();self.wfile.write(data)
    def forward(self):
        if self.path not in ('/increment','/health'):
            return self.send_data(404,b'{"error":"NOT_FOUND"}')
        try:
            if self.headers.get('Transfer-Encoding'): raise ValueError('Unsupported transfer coding')
            lengths=self.headers.get_all('Content-Length',[])
            if len(lengths)>1: raise ValueError('Duplicate length')
            length=int(lengths[0]) if lengths else 0
            if not 0<=length<=4096: raise ValueError('Size')
            body=self.rfile.read(length)
            if len(body)!=length: raise ValueError('Truncated')
        except (ValueError,TimeoutError,OSError): return self.send_data(400,b'{"error":"INVALID_INPUT"}')
        conn=http.client.HTTPConnection(self.server.upstream.hostname,self.server.upstream.port,timeout=UPSTREAM_TIMEOUT)
        try:
            conn.request(self.command,self.path,body=body,headers={
                'Content-Type':self.headers.get('Content-Type','')})
            resp=conn.getresponse();data=resp.read(65537)
            if len(data)>65536: raise ValueError('Upstream response too large')
            status=resp.status
        except (OSError,http.client.HTTPException,ValueError):
            return self.send_data(502,b'{"error":"UPSTREAM_UNAVAILABLE"}')
        finally: conn.close()
        self.send_data(status,data)
    do_GET=forward
    do_POST=forward
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--host',default=os.getenv('WEB_HOST','127.0.0.1'))
    parser.add_argument('--port',type=int,default=int(os.getenv('WEB_PORT','8080')))
    parser.add_argument('--upstream',default=os.getenv('UPSTREAM','http://127.0.0.1:8081'))
    args=parser.parse_args();raise_open_file_limit()
    server=NumbersHTTPServer((args.host,args.port),Proxy)
    server.upstream=urlsplit(args.upstream);server.daemon_threads=True
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()
