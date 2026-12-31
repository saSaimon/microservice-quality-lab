"""Inventory owns stock and reservation state; atomic SQLite transaction per write."""
from .common import cli,server,connect,INTERNAL
import re,time
STOCK={"LAMP":1000,"MUG":1000,"CABLE":1000,"RARE":2}
def make_dispatch(args):
    args.db.parent.mkdir(parents=True,exist_ok=True)
    with connect(args.db) as db:
        db.executescript("""CREATE TABLE IF NOT EXISTS stock(sku TEXT PRIMARY KEY,initial INTEGER NOT NULL,available INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS reservations(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,sku TEXT NOT NULL,qty INTEGER NOT NULL,state TEXT NOT NULL);""")
        db.executemany("INSERT OR IGNORE INTO stock VALUES(?,?,?)",[(s,n,n) for s,n in STOCK.items()])
    def dispatch(method,path,h,body):
        if method=="GET" and path in ("/health","/ready"):return 200,{"code":"HEALTHY"}
        if h.get("X-Lab-Internal")!=INTERNAL:return 403,{"code":"INTERNAL_ONLY"}
        parts=path.strip("/").split("/")
        with connect(args.db) as db:
            if method=="GET" and len(parts)==2 and parts[0]=="stock":
                row=db.execute("SELECT * FROM stock WHERE sku=?",(parts[1],)).fetchone()
                return (200,dict(row)) if row else (404,{"code":"UNKNOWN_SKU"})
            if method=="GET" and len(parts)==2 and parts[0]=="reservations":
                row=db.execute("SELECT * FROM reservations WHERE id=?",(parts[1],)).fetchone()
                return (200,dict(row)) if row else (404,{"code":"NOT_FOUND"})
            if method=="POST" and path=="/reserve":
                if set(body)!={"id","tenant","sku","qty"}:return 400,{"code":"INVALID_REQUEST"}
                oid=body["id"];tenant=body["tenant"];sku=body["sku"];qty=body["qty"]
                if not isinstance(oid,str) or not re.fullmatch(r"[A-Z]-[0-9a-f]{16}",oid) or tenant not in ("alpha","beta") or not isinstance(sku,str) or type(qty) is not int or not 1<=qty<=10:return 400,{"code":"INVALID_REQUEST"}
                fault=h.get("X-Lab-Fault")
                if fault=="inventory_timeout_before":
                    time.sleep(.65);return 503,{"code":"TEMPORARY"}
                if fault=="inventory_failure":return 503,{"code":"TEMPORARY"}
                db.execute("BEGIN IMMEDIATE")
                prev=db.execute("SELECT * FROM reservations WHERE id=?",(oid,)).fetchone()
                if prev and (prev["tenant"],prev["sku"],prev["qty"])!=(tenant,sku,qty):return 409,{"code":"RESERVATION_CONFLICT"}
                if prev and prev["state"]=="active":return 200,{"code":"RESERVED","id":oid}
                item=db.execute("SELECT * FROM stock WHERE sku=?",(sku,)).fetchone()
                if not item:return 404,{"code":"UNKNOWN_SKU"}
                if item["available"]<qty:return 409,{"code":"OUT_OF_STOCK"}
                db.execute("UPDATE stock SET available=available-? WHERE sku=?",(qty,sku))
                if prev:db.execute("UPDATE reservations SET state='active' WHERE id=?",(oid,))
                else:db.execute("INSERT INTO reservations VALUES(?,?,?,?,'active')",(oid,tenant,sku,qty))
                db.commit()
                if fault=="inventory_timeout_after":
                    time.sleep(.65);return 503,{"code":"AMBIGUOUS"}
                if fault=="inventory_ambiguous":return 503,{"code":"AMBIGUOUS"}
                return 200,{"code":"RESERVED","id":oid}
            if method=="POST" and len(parts)==3 and parts[0]=="reservations" and parts[2]=="release":
                oid=parts[1];db.execute("BEGIN IMMEDIATE")
                row=db.execute("SELECT * FROM reservations WHERE id=?",(oid,)).fetchone()
                if not row:return 404,{"code":"NOT_FOUND"}
                if row["state"]=="active":
                    db.execute("UPDATE stock SET available=available+? WHERE sku=?",(row["qty"],row["sku"]))
                    db.execute("UPDATE reservations SET state='released' WHERE id=?",(oid,))
                db.commit()
                return 200,{"code":"RELEASED","id":oid}
        return 404,{"code":"NOT_FOUND"}
    return dispatch
if __name__=="__main__":
    a=cli(8851)
    if not a.db:raise SystemExit("--db required")
    server(a,make_dispatch(a))
