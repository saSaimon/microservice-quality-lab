"""Standard-library HTTP/SQLite shared transport; all default addresses local."""
import argparse,http.client,json,sqlite3,time
from pathlib import Path
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit
INTERNAL="fictional-local-only"
@contextmanager
def connect(path):
    db=sqlite3.connect(path,timeout=5)
    db.row_factory=sqlite3.Row
    try:
        with db:yield db
    finally:db.close()
def call(base,method,path,body=None,headers=None,timeout=0.35):
    u=urlsplit(base);headers=dict(headers or {})
    if body is not None:
        headers["Content-Type"]="application/json"
        body=json.dumps(body).encode()
    conn=http.client.HTTPConnection(u.hostname,u.port,timeout=timeout)
    try:
        conn.request(method,path,body=body,headers=headers)
        response=conn.getresponse();return response.status,json.loads(response.read())
    finally:conn.close()
def server(args,dispatch):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def route(self,method):
            path=urlsplit(self.path).path
            body=None
            try:
                if method=="POST":
                    length=int(self.headers.get("Content-Length","0"))
                    if not 0<length<=8192:raise ValueError()
                    body=json.loads(self.rfile.read(length))
                    if not isinstance(body,dict):raise ValueError()
                status,result=dispatch(method,path,self.headers,body)
            except (ValueError,TypeError,json.JSONDecodeError):status,result=400,{"code":"INVALID_REQUEST"}
            except (OSError,http.client.HTTPException):status,result=503,{"code":"DEPENDENCY_UNAVAILABLE"}
            except sqlite3.Error:status,result=503,{"code":"STORAGE_UNAVAILABLE"}
            data=json.dumps(result).encode()
            try:
                self.send_response(status);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)
            except (BrokenPipeError,ConnectionResetError):pass
        def do_GET(self):self.route("GET")
        def do_POST(self):self.route("POST")
    class Server(ThreadingHTTPServer):
        request_queue_size=128
        daemon_threads=True
    s=Server((args.host,args.port),Handler)
    print(f"Service ready {args.host}:{args.port}",flush=True)
    try:s.serve_forever(poll_interval=.04)
    except KeyboardInterrupt:pass
    finally:s.server_close()
def cli(default):
    p=argparse.ArgumentParser();p.add_argument("--host",default="127.0.0.1");p.add_argument("--port",type=int,default=default)
    p.add_argument("--db",type=Path);p.add_argument("--dependency");p.add_argument("--mutation",default="none")
    return p.parse_args()
