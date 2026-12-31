"""Public local gateway with demo identity and role enforcement."""
from .common import cli,server,call,INTERNAL
import http.client
TOKENS={f"{t}-{r}":(t,r) for t in ("alpha","beta") for r in ("manager","viewer")}
def make_dispatch(args):
    def dispatch(method,path,h,body):
        if method=="GET" and path=="/health":return 200,{"code":"HEALTHY"}
        if method=="GET" and path=="/ready":
            try:status,_=call(args.dependency,"GET","/ready",timeout=1.2)
            except (OSError,http.client.HTTPException):status=503
            return (200,{"code":"READY"}) if status==200 else (503,{"code":"NOT_READY"})
        auth=h.get("Authorization","")
        identity=TOKENS.get(auth[7:]) if auth.startswith("Bearer ") else None
        if not identity:return 401,{"code":"UNAUTHENTICATED"}
        tenant,role=identity
        if method=="POST" and role!="manager":return 403,{"code":"MANAGER_REQUIRED"}
        if not (path=="/orders" or path.startswith("/orders/")):return 404,{"code":"NOT_FOUND"}
        headers={"X-Lab-Internal":INTERNAL,"X-Lab-Tenant":tenant}
        for key in ("Idempotency-Key","X-Lab-Fault"):
            if key in h:headers[key]=h[key]
        try:return call(args.dependency,method,path,body,headers,timeout=1.6)
        except (OSError,http.client.HTTPException):return 503,{"code":"DEPENDENCY_UNAVAILABLE"}
    return dispatch
if __name__=="__main__":
    a=cli(8853)
    if not a.dependency:raise SystemExit("--dependency required")
    server(a,make_dispatch(a))
