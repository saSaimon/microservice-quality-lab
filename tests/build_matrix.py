"""Explicit risk partitions. Every manifest case is one independently evaluated scenario."""
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
cases=[]
def add(group,title,steps,kind="scenario",**extra):
    cases.append({"id":f"MSQ-{len(cases)+1:03}","group":group,"title":title,"kind":kind,"steps":steps,**extra})
def step(method,path,status,token="alpha-manager",body=None,key=None,headers=None,fields=None,effect=None,raw=None,service="gateway"):
    row=dict(method=method,path=path,status=status,token=token,service=service)
    if fields is None:
        code=None
        if status==401:code="UNAUTHENTICATED"
        elif status==403:code="INTERNAL_ONLY" if service!="gateway" else "MANAGER_REQUIRED"
        elif status==400:code="CONFIRMATION_REQUIRED" if path.endswith("/cancel") else "INVALID_REQUEST"
        elif status==404:code="UNKNOWN_SKU" if method=="POST" and path=="/orders" else "NOT_FOUND"
        elif status==409:code="KEY_CONFLICT"
        elif status==503:
            fault=(headers or {}).get("X-Lab-Fault")
            code="ORDER_WRITE_FAILED" if fault=="order_write_failure" else "RELEASE_FAILED" if fault=="release_failure" else "DEPENDENCY_FAILED"
        elif status==200 and path=="/health":code="HEALTHY"
        elif status==200 and path=="/ready":code="HEALTHY" if service=="inventory" else "READY"
        if code:fields={"code":code}
    for k,v in dict(body=body,key=key,headers=headers,fields=fields,effect=effect,raw=raw).items():
        if v is not None:row[k]=v
    return row
def payload(sku="LAMP",qty=2,customer="Synthetic-$case"):return dict(sku=sku,quantity=qty,customer=customer)
def create(tenant="alpha",sku="LAMP",qty=2,key="key-$case",customer="Synthetic-$case",status=201,fault=None,effect="create"):
    return step("POST","/orders",status,tenant+"-manager",payload(sku,qty,customer),key,{"X-Lab-Fault":fault} if fault else None,
      fields={"tenant":tenant,"sku":sku,"quantity":qty,"customer":customer.strip(),"key":key.strip(),"status":"processing"} if status in (200,201) else {"code":"OUT_OF_STOCK"} if status==409 else None,
      effect={"type":effect,"tenant":tenant,"key":key.strip(),"sku":sku,"qty":qty,"customer":customer.strip()} if effect else None)
def order(tenant="alpha",key="key-$case",status=200,order_status="processing",token=None):
    return step("GET",f"/orders/$id:{tenant}:{key}",status,token or tenant+"-manager",fields={"tenant":tenant,"status":order_status} if status==200 else None)
def cancel(tenant="alpha",key="key-$case",token=None,status=200,confirm=True,fault=None,effect="cancel"):
    return step("POST",f"/orders/$id:{tenant}:{key}/cancel",status,token or tenant+"-manager",{"confirmed":confirm},headers={"X-Lab-Fault":fault} if fault else None,
                fields={"status":"cancelled","tenant":tenant} if status==200 else None,
                effect={"type":effect,"tenant":tenant,"key":key.strip()} if effect else None)
# Gateway authentication partitions protect list, detail, create and cancel separately.
for label,token,auth in [("missing",None,None),("unknown","invalid",None),("case mismatch","Alpha-manager",None),("wrong scheme",None,"Basic alpha-manager"),("wrong prefix",None,"bearer alpha-manager")]:
    for method,path,name in [("GET","/orders","list"),("GET","/orders/A-0000000000000000","detail"),("POST","/orders","create"),("POST","/orders/A-0000000000000000/cancel","cancel")]:
        body=payload() if name=="create" else {"confirmed":True} if name=="cancel" else None
        add("Authentication",f"{label} auth: {name}",[step(method,path,401,token,body,key="key-$case" if name=="create" else None,headers={"Authorization":auth} if auth else None)])
# Actual access across independent tenant setup with read and state checks.
for tenant,other in [("alpha","beta"),("beta","alpha")]:
    for role in ("manager","viewer"):
        t=f"{tenant}-{role}";foreign=f"{other}-{role}"
        add("Authorization",f"{t} reads own order",[create(tenant),order(tenant,token=t)])
        add("Authorization",f"{foreign} cannot read {tenant} order",[create(tenant),order(tenant,token=foreign,status=404)])
        add("Authorization",f"{foreign} tenant list hides {tenant} order",[create(tenant),step("GET","/orders",200,foreign,fields={"items_exclude":"$id:"+tenant+":key-$case"})])
    add("Authorization",f"{tenant} viewer cannot create",[step("POST","/orders",403,tenant+"-viewer",payload(),"key-$case")])
    add("Authorization",f"{tenant} viewer cannot cancel own order",[create(tenant),cancel(tenant,token=tenant+"-viewer",status=403,effect=None),order(tenant)])
    add("Authorization",f"{other} manager cannot cancel {tenant} order",[create(tenant),cancel(tenant,token=other+"-manager",status=404,effect=None),order(tenant)])
# Invalid bodies and input partitions.
for value in [-1,0,11,100,1.5,10.1,"1","10","",None,True,False,[],{},[1]]:
    add("Quantity validation",f"reject quantity {value!r}",[step("POST","/orders",400,body=payload(qty=value),key="key-$case")])
for value in [""," ","\t","\n", "X"*81,"X"*100,None,0,True,[],{}]:
    add("Customer validation",f"reject customer {str(value)[:10]!r} length/type {len(value) if isinstance(value,str) else type(value).__name__}",[step("POST","/orders",400,body=payload(customer=value),key="key-$case")])
for value,status in [("",404),("lamp",404),("LAMP ",404),(" UNKNOWN",404),("UNKNOWN",404),(None,400),(2,400),(True,400),([],400),({},400)]:
    add("SKU validation",f"reject SKU {value!r}",[step("POST","/orders",status,body=payload(sku=value),key="key-$case")])
for missing in ["sku","quantity","customer"]:
    b=payload();b.pop(missing)
    add("Body validation",f"required {missing} missing",[step("POST","/orders",400,body=b,key="key-$case")])
for name,raw in [("truncated","{"),("array","[]"),("null","null"),("bool","true"),("two documents","{}{}"),("empty",""),("invalid syntax","{bad}"),("oversize"," "*8193)]:
    add("Body validation",f"invalid JSON {name}",[step("POST","/orders",400,key="key-$case",raw=raw)])
add("Body validation","unknown extra field",[step("POST","/orders",400,body={**payload(),"tenant":"beta"},key="key-$case")])
for label,key in [("missing",None),("empty",""),("space only","  "),("129 chars","X"*129),("256 chars","Y"*256)]:
    add("Idempotency validation",f"invalid key {label}",[step("POST","/orders",400,body=payload(),key=key)])
# Positive stock boundaries and pricing-independent quantities.
for tenant in ("alpha","beta"):
    for sku in ("LAMP","MUG","CABLE"):
        for qty in (1,5,10):
            add("Creation & consistency",f"{tenant} {sku} quantity {qty} reservation reconciled",[create(tenant,sku,qty),order(tenant)])
for label,customer in [("one character","Z"),("80 characters","X"*80),("normalized whitespaces","  Synthetic-$case  "),("Unicode","অর্ডার-$case"),("apostrophe","O'Connor-$case")]:
    add("Creation & consistency",f"customer {label}",[create(customer=customer),order()])
for key,label in [("z","single char key"),("k"*128,"128 char key"),("  key-$case  ","trimmed key")]:
    add("Creation & consistency",label,[create(key=key),order(key=key.strip())])
# Same-key replay, conflicts, tenant scoping and current-state replay.
for tenant in ("alpha","beta"):
    for sku in ("LAMP","MUG","CABLE"):
        add("Idempotency",f"{tenant} {sku} exact replay has no second stock decrement",[create(tenant,sku),create(tenant,sku,status=200,effect=None),order(tenant)])
    for field,value in [("sku","MUG"),("quantity",1),("quantity",10),("customer","Changed")]:
        b=payload();b[field]=value
        add("Idempotency",f"{tenant} conflicting {field}={value}",[create(tenant),step("POST","/orders",409,tenant+"-manager",b,"key-$case"),order(tenant)])
    add("Idempotency",f"{tenant} normalized key/customer replay",[create(tenant),create(tenant,key=" key-$case ",customer=" Synthetic-$case ",status=200,effect=None),order(tenant)])
    add("Idempotency",f"{tenant} replay after cancellation returns current state",[create(tenant),cancel(tenant),step("POST","/orders",200,tenant+"-manager",payload(),"key-$case",fields={"status":"cancelled","tenant":tenant})])
for sku in ("LAMP","MUG","CABLE"):
    add("Idempotency",f"{sku} same key isolated across tenants",[create("alpha",sku),create("beta",sku),order("alpha"),order("beta")])
# State transition, no-write confirmation, release failure/retry.
for tenant in ("alpha","beta"):
    for sku in ("LAMP","MUG","CABLE"):
        add("Cancellation",f"{tenant} {sku}: release and read-back",[create(tenant,sku),cancel(tenant),order(tenant,order_status="cancelled")])
        add("Cancellation",f"{tenant} {sku}: repeat cancellation idempotency",[create(tenant,sku),cancel(tenant),cancel(tenant,effect=None),order(tenant,order_status="cancelled")])
        add("Cancellation",f"{tenant} {sku}: dependency release failure, confirmed retry",[create(tenant,sku),cancel(tenant,status=503,fault="release_failure",effect=None),order(tenant),cancel(tenant),order(tenant,order_status="cancelled")])
    for confirm in (False,None,1,"true",[],{}):
        add("Cancellation",f"{tenant}: rejected confirmation {confirm!r}",[create(tenant),cancel(tenant,status=400,confirm=confirm,effect=None),order(tenant)])
    add("Cancellation",f"{tenant}: missing order",[step("POST","/orders/A-0000000000000000/cancel",404,tenant+"-manager",{"confirmed":True})])
# Failure before reservation vs ambiguous/timeout after reservation vs post-reservation order write failure.
for tenant in ("alpha","beta"):
    for sku in ("LAMP","MUG"):
        for fault,compensated in [("inventory_failure",False),("inventory_timeout_before",False),("inventory_ambiguous",True),("inventory_timeout_after",True),("order_write_failure",True)]:
            add("Dependency & compensation",f"{tenant} {sku}: {fault}",[create(tenant,sku,status=503,fault=fault,effect="compensated" if compensated else None)])
    for fault,compensated in [("inventory_failure",False),("inventory_ambiguous",True),("inventory_timeout_after",True),("order_write_failure",True)]:
        add("Dependency & compensation",f"{tenant}: retry same key after {fault}",[create(tenant,status=503,fault=fault,effect="compensated" if compensated else None),create(tenant),order(tenant)])
for tenant,other in [("alpha","beta"),("beta","alpha")]:
    add("Stock boundary",f"{tenant} uses last two scarce units; {other} out-of-stock; release restores",[create(tenant,"RARE",2),create(other,"RARE",1,key="second-$case",status=409,effect=None),cancel(tenant),create(other,"RARE",1,key="second-$case"),cancel(other,key="second-$case")])
# Internal service boundary calls and health/readiness.
for service,path in [("order","/orders"),("inventory","/stock/LAMP"),("inventory","/reservations/A-0000000000000000")]:
    for label,value in [("missing",None),("wrong","invalid")]:
        add("Internal boundaries",f"{service} {path} {label} internal credential",[step("GET",path,403,None,headers={"X-Lab-Internal":value} if value else None,service=service)])
for service in ("gateway","order","inventory"):
    for route in ("/health","/ready"):
        add("Health & recovery",f"{service} {route} healthy",[step("GET",route,200,None,service=service)])
for dependency in ("inventory","order"):
    add("Health & recovery",f"{dependency} stopped: gateway not ready, no write; restart recovers",[],kind="recovery",dependency=dependency)
for tenant in ("alpha","beta"):
    add("Concurrency",f"{tenant}: eight simultaneous same-key requests create one order/reservation",[],kind="concurrency",tenant=tenant,mode="same_key")
add("Concurrency","two tenants compete for last two scarce units; exactly one succeeds",[],kind="concurrency",mode="scarce")
# Product mutants are separate actual executions paired with clean control.
for mutation,scenario in [("cross_tenant","cross_alpha"),("cross_tenant","cross_beta"),("skip_compensation","write_alpha"),("skip_compensation","write_beta"),("false_success","failure_alpha"),("false_success","failure_beta"),("cancel_without_release","cancel_alpha"),("cancel_without_release","cancel_beta")]:
    add("Mutation detection",f"detect {mutation}: {scenario}",[],kind="mutation",mutation=mutation,scenario=scenario)
assert 200<=len(cases)<=260,len(cases)
assert len({c["title"] for c in cases})==len(cases)
(ROOT/"fixtures/matrix.json").write_text(json.dumps({"version":1,"cases":cases},ensure_ascii=False,indent=2)+"\n")
print(len(cases),"logical cases")
