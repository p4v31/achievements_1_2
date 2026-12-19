"""HTTP adapter; NumberRepository handles PostgreSQL state and transactions."""
import argparse
import json
import logging
import os
import resource
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from repository import repository

class NumbersHTTPServer(ThreadingHTTPServer):
    # SocketServer's default backlog (5) is too small for a synchronous burst.
    request_queue_size = 1024

MAX_BODY = 4096
# Requests wait for a connection of the database pool; wait longer than that queue.
SOCKET_TIMEOUT = 65
def init_database():
    repository.initialize()

def process(number, request_id):
    return repository.process(number, request_id)

def raise_open_file_limit(target=65536):
    # Containers start with a soft limit of 1024 open files, and every request here
    # holds one of them until the database queue has processed it.
    soft,hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    want = target if hard==resource.RLIM_INFINITY else min(hard,target)
    if soft<want: resource.setrlimit(resource.RLIMIT_NOFILE,(want,hard))

def unique_object(pairs):
    obj = {}
    for key,value in pairs:
        if key in obj: raise ValueError('Duplicate JSON key')
        obj[key]=value
    return obj

class Handler(BaseHTTPRequestHandler):
    server_version = 'NumbersApp/1.0'
    def setup(self):
        super().setup(); self.connection.settimeout(SOCKET_TIMEOUT)
    def log_message(self,*args): pass
    def send_json(self,status,payload):
        data=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.end_headers(); self.wfile.write(data)
    def error(self,status,code,request_id,**context):
        logging.error(json.dumps({'request_id':request_id,'error':code,**context},ensure_ascii=False))
        self.send_json(status,{'error':code})
    def do_GET(self):
        if self.path!='/health': return self.send_json(404,{'error':'NOT_FOUND'})
        try:
            repository.health()
        except Exception: return self.send_json(503,{'status':'unavailable'})
        self.send_json(200,{'status':'ok','max_number':self.server.max_number})
    def do_POST(self):
        request_id=str(uuid.uuid4())
        if self.path!='/increment': return self.error(404,'NOT_FOUND',request_id)
        try:
            if self.headers.get('Transfer-Encoding'): raise ValueError('Transfer coding not supported')
            lengths=self.headers.get_all('Content-Length', [])
            if len(lengths)!=1: raise ValueError('Exactly one Content-Length required')
            length=int(lengths[0])
            if not 0 < length <= MAX_BODY: raise ValueError('Body size')
            if self.headers.get('Content-Type','').split(';')[0].strip().lower()!='application/json':
                raise ValueError('Content type')
            raw=self.rfile.read(length)
            if len(raw)!=length: raise ValueError('Truncated body')
            obj=json.loads(raw.decode('utf-8'),object_pairs_hook=unique_object)
            if not isinstance(obj,dict) or set(obj)!={'number'}: raise ValueError('Object fields')
            number=obj['number']
            if type(number) is not int or not 0 <= number <= self.server.max_number:
                raise ValueError('Number type or range')
        except (ValueError,UnicodeError,TimeoutError,OSError,RecursionError):
            return self.error(400,'INVALID_INPUT',request_id)
        try: outcome=process(number,request_id)
        except Exception as exc:
            return self.error(503,'DATABASE_UNAVAILABLE',request_id,exception=type(exc).__name__)
        if outcome!='OK': return self.error(409,outcome,request_id,number=number)
        logging.info(json.dumps({'request_id':request_id,'outcome':'OK','number':number}))
        self.send_json(200,{'result':number+1})

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--host',default=os.getenv('APP_HOST','127.0.0.1'))
    parser.add_argument('--port',type=int,default=int(os.getenv('APP_PORT','8081')))
    parser.add_argument('--max-number',type=int,default=int(os.getenv('MAX_NUMBER','1000000')))
    parser.add_argument('--init-db',action='store_true')
    args=parser.parse_args()
    if not 0 <= args.max_number <= 9223372036854775806: parser.error('MAX_NUMBER outside bigint range')
    # The default logging stream is stderr; the assignment requires stdout.
    logging.basicConfig(stream=sys.stdout,level=logging.INFO,format='%(message)s',force=True)
    if args.init_db: init_database()
    raise_open_file_limit()
    server=NumbersHTTPServer((args.host,args.port),Handler);server.daemon_threads=True
    server.max_number=args.max_number
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()
