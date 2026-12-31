"""Actual in-network service smoke when launched from the gateway container."""
import argparse,json,uuid
from services.common import call,INTERNAL

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--gateway-port",type=int,default=8853);p.add_argument("--inventory-host",choices=("inventory","127.0.0.1"),default="inventory");p.add_argument("--inventory-port",type=int,default=8851);a=p.parse_args()
    gateway=f"http://127.0.0.1:{a.gateway_port}";inventory=f"http://{a.inventory_host}:{a.inventory_port}"
    internal={"X-Lab-Internal":INTERNAL};owner={"Authorization":"Bearer alpha-manager","Idempotency-Key":"compose-"+uuid.uuid4().hex}
    checks={};trace=[]
    def observe(base,method,path,body=None,headers=None):
        status,result=call(base,method,path,body,headers,timeout=3);trace.append({"method":method,"path":path,"status":status,"body":result});return status,result
    ready,_=observe(gateway,"GET","/ready");checks["gateway_ready"]=ready==200
    _,before=observe(inventory,"GET","/stock/LAMP",headers=internal)
    pld={"sku":"LAMP","quantity":2,"customer":"Compose smoke"}
    status,created=observe(gateway,"POST","/orders",pld,owner);checks["created"]=status==201
    if status==201:
        oid=created["id"];replay,duplicate=observe(gateway,"POST","/orders",pld,owner)
        checks["idempotent"]=replay==200 and duplicate["id"]==oid
        _,reserved=observe(inventory,"GET","/reservations/"+oid,headers=internal)
        _,middle=observe(inventory,"GET","/stock/LAMP",headers=internal)
        checks["reservation"]=reserved["state"]=="active" and reserved["qty"]==2 and middle["available"]==before["available"]-2
        foreign,_=observe(gateway,"GET","/orders/"+oid,headers={"Authorization":"Bearer beta-manager"})
        checks["tenant_isolation"]=foreign==404
        cancelled,body=observe(gateway,"POST","/orders/"+oid+"/cancel",{"confirmed":True},owner)
        _,after=observe(inventory,"GET","/stock/LAMP",headers=internal)
        _,released=observe(inventory,"GET","/reservations/"+oid,headers=internal)
        checks["cancel_release"]=cancelled==200 and body["status"]=="cancelled" and released["state"]=="released" and after["available"]==before["available"]
    result={"checks":checks,"trace":trace,"gate":"PASS" if all(checks.values()) else "BLOCKED"}
    print(json.dumps(result,indent=2));return int(result["gate"]!="PASS")
if __name__=="__main__":raise SystemExit(main())
