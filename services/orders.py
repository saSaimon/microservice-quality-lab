"""Order service owns order state and coordinates inventory reservation compensation."""
from .common import cli,server,connect,call,INTERNAL
import hashlib,threading,http.client,re
def order_id(tenant,key):return tenant[0].upper()+"-"+hashlib.sha256((tenant+":"+key).encode()).hexdigest()[:16]
def make_dispatch(args):
    args.db.parent.mkdir(parents=True,exist_ok=True)
    with connect(args.db) as db:
        db.executescript("""CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,key TEXT NOT NULL,sku TEXT NOT NULL,quantity INTEGER NOT NULL,customer TEXT NOT NULL,status TEXT NOT NULL,UNIQUE(tenant,key));""")
    lock=threading.RLock()
    def dependency(method,path,body=None,fault=None):
        headers={"X-Lab-Internal":INTERNAL}
        if fault:headers["X-Lab-Fault"]=fault
        try:return call(args.dependency,method,path,body,headers)
        except (OSError,http.client.HTTPException):return 503,{"code":"DEPENDENCY_TIMEOUT"}
    def compensate(oid):
        status,_=dependency("GET",f"/reservations/{oid}")
        if status==200:
            release,_=dependency("POST",f"/reservations/{oid}/release",{})
            return release==200
        return status==404
    def dispatch(method,path,h,body):
        if method=="GET" and path=="/health":return 200,{"code":"HEALTHY"}
        if method=="GET" and path=="/ready":
            status,_=dependency("GET","/health")
            return (200,{"code":"READY"}) if status==200 else (503,{"code":"NOT_READY"})
        if h.get("X-Lab-Internal")!=INTERNAL:return 403,{"code":"INTERNAL_ONLY"}
        tenant=h.get("X-Lab-Tenant")
        if tenant not in ("alpha","beta"):return 403,{"code":"FORBIDDEN"}
        fault=h.get("X-Lab-Fault")
        parts=path.strip("/").split("/")
        with lock,connect(args.db) as db:
            if method=="GET" and path=="/orders":
                rows=db.execute("SELECT * FROM orders WHERE tenant=? ORDER BY rowid",(tenant,)).fetchall()
                return 200,{"items":[dict(x) for x in rows]}
            if method=="GET" and len(parts)==2 and parts[0]=="orders":
                row=db.execute("SELECT * FROM orders WHERE id=?",(parts[1],)).fetchone()
                if not row or (row["tenant"]!=tenant and args.mutation!="cross_tenant"):return 404,{"code":"NOT_FOUND"}
                return 200,dict(row)
            if method=="POST" and path=="/orders":
                key=h.get("Idempotency-Key","").strip()
                if set(body)!={"sku","quantity","customer"} or not 1<=len(key)<=128:return 400,{"code":"INVALID_REQUEST"}
                sku=body["sku"];qty=body["quantity"];customer=body["customer"]
                if not isinstance(sku,str) or type(qty) is not int or not 1<=qty<=10 or not isinstance(customer,str) or not 1<=len(customer.strip())<=80:return 400,{"code":"INVALID_REQUEST"}
                customer=customer.strip();oid=order_id(tenant,key)
                prev=db.execute("SELECT * FROM orders WHERE tenant=? AND key=?",(tenant,key)).fetchone()
                if prev:
                    if (prev["sku"],prev["quantity"],prev["customer"])!=(sku,qty,customer):return 409,{"code":"KEY_CONFLICT"}
                    return 200,dict(prev)
                rs,rb=dependency("POST","/reserve",{"id":oid,"tenant":tenant,"sku":sku,"qty":qty},fault)
                if rs!=200:
                    if args.mutation=="false_success":return 201,{"id":oid,"tenant":tenant,"sku":sku,"quantity":qty,"customer":customer,"status":"processing","key":key}
                    if rs in (404,409,400):return rs,rb
                    reconciled=compensate(oid)
                    return 503,{"code":"DEPENDENCY_FAILED" if reconciled else "RECOVERY_REQUIRED"}
                if fault=="order_write_failure":
                    if args.mutation=="skip_compensation":return 503,{"code":"ORDER_WRITE_FAILED"}
                    reconciled=compensate(oid)
                    return 503,{"code":"ORDER_WRITE_FAILED" if reconciled else "RECOVERY_REQUIRED"}
                db.execute("INSERT INTO orders VALUES(?,?,?,?,?,?,'processing')",(oid,tenant,key,sku,qty,customer));db.commit()
                return 201,dict(db.execute("SELECT * FROM orders WHERE id=?",(oid,)).fetchone())
            if method=="POST" and len(parts)==3 and parts[0]=="orders" and parts[2]=="cancel":
                if body!={"confirmed":True} or body.get("confirmed") is not True:return 400,{"code":"CONFIRMATION_REQUIRED"}
                oid=parts[1];row=db.execute("SELECT * FROM orders WHERE id=? AND tenant=?",(oid,tenant)).fetchone()
                if not row:return 404,{"code":"NOT_FOUND"}
                if row["status"]=="cancelled":return 200,dict(row)
                if fault=="release_failure":return 503,{"code":"RELEASE_FAILED"}
                if args.mutation!="cancel_without_release":
                    rs,_=dependency("POST",f"/reservations/{oid}/release",{})
                    if rs!=200:return 503,{"code":"RELEASE_FAILED"}
                # The local write completes after confirmed idempotent release. No outcome is claimed earlier.
                db.execute("UPDATE orders SET status='cancelled' WHERE id=?",(oid,));db.commit()
                return 200,dict(db.execute("SELECT * FROM orders WHERE id=?",(oid,)).fetchone())
        return 404,{"code":"NOT_FOUND"}
    return dispatch
if __name__=="__main__":
    a=cli(8852)
    if not a.db or not a.dependency:raise SystemExit("--db and --dependency required")
    server(a,make_dispatch(a))
