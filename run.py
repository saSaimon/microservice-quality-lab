#!/usr/bin/env python3
"""Execute independent HTTP integration scenarios and cross-service SQLite state oracles."""
import argparse,copy,csv,datetime as dt,hashlib,http.client,json,os,re,socket,sqlite3,subprocess,sys,tempfile,time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import threading
from pathlib import Path
import xml.etree.ElementTree as ET
ROOT=Path(__file__).resolve().parent
MANIFEST=ROOT/"fixtures/matrix.json"
FIXTURE=json.loads(MANIFEST.read_text())["cases"]

def port():
    with socket.socket() as s:s.bind(("127.0.0.1",0));return s.getsockname()[1]
class Cluster:
    def __init__(self,directory,mutation="none"):
        self.dir=Path(directory);self.dir.mkdir(parents=True,exist_ok=True)
        self.ports={x:port() for x in ("inventory","order","gateway")}
        while len(set(self.ports.values()))!=3:self.ports={x:port() for x in self.ports}
        self.paths={"inventory":self.dir/"stock.sqlite","order":self.dir/"orders.sqlite"}
        self.processes={};self.logs={};self.mutation=mutation
    def start(self,name):
        module={"inventory":"inventory","order":"orders","gateway":"gateway"}[name]
        cmd=[sys.executable,"-m","services."+module,"--port",str(self.ports[name])]
        if name!="gateway":cmd+=["--db",str(self.paths[name])]
        if name=="order":cmd+=["--dependency",f"http://127.0.0.1:{self.ports['inventory']}","--mutation",self.mutation]
        if name=="gateway":cmd+=["--dependency",f"http://127.0.0.1:{self.ports['order']}"]
        log=(self.dir/(name+".log")).open("ab");self.logs[name]=log
        proc=subprocess.Popen(cmd,cwd=ROOT,stdout=log,stderr=log);self.processes[name]=proc
        for _ in range(100):
            if proc.poll() is not None:raise RuntimeError(name+" exited; inspect log")
            try:
                if request(self,name,"GET","/health",None)["status"]==200:return
            except OSError:pass
            time.sleep(.04)
        raise RuntimeError(name+" readiness timeout")
    def stop(self,name):
        proc=self.processes.pop(name,None)
        if proc and proc.poll() is None:
            proc.terminate()
            try:proc.wait(timeout=4)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()
        log=self.logs.pop(name,None)
        if log:log.close()
    def __enter__(self):
        try:
            for name in ("inventory","order","gateway"):self.start(name)
            return self
        except Exception:
            self.__exit__(None,None,None);raise
    def __exit__(self,*_):
        for name in ("gateway","order","inventory"):self.stop(name)
def request(cluster,service,method,path,token,body=None,key=None,headers=None,raw=None):
    if hasattr(cluster,"request"):
        return cluster.request(service,method,path,token,body,key,headers,raw)
    h={"Content-Type":"application/json"}
    if token is not None:h["Authorization"]="Bearer "+token
    if key is not None:h["Idempotency-Key"]=key
    h.update(headers or {})
    data=raw if raw is not None else json.dumps(body) if body is not None else None
    conn=http.client.HTTPConnection("127.0.0.1",cluster.ports[service],timeout=3);start=time.perf_counter()
    try:
        conn.request(method,path,body=data,headers=h)
        response=conn.getresponse()
        return {"service":service,"method":method,"path":path,"status":response.status,"body":json.loads(response.read()),"content_type":response.getheader("Content-Type"),"elapsed_ms":round((time.perf_counter()-start)*1000,3)}
    finally:conn.close()
def snapshot(cluster):
    if hasattr(cluster,"snapshot"):return cluster.snapshot()
    def read(path,table,key):
        with sqlite3.connect(path.as_uri()+"?mode=ro",uri=True) as db:
            db.row_factory=sqlite3.Row
            return {r[key]:dict(r) for r in db.execute("SELECT * FROM "+table)}
    return {"stock":read(cluster.paths["inventory"],"stock","sku"),"reservations":read(cluster.paths["inventory"],"reservations","id"),"orders":read(cluster.paths["order"],"orders","id")}
def oid(tenant,key):return tenant[0].upper()+"-"+hashlib.sha256(f"{tenant}:{key}".encode()).hexdigest()[:16]
def substitute(value,cid):
    if isinstance(value,str):
        value=value.replace("$case",cid)
        return re.sub(r"\$id:(alpha|beta):([a-zA-Z0-9-]+)",lambda m:oid(m.group(1),m.group(2)),value)
    if isinstance(value,list):return [substitute(v,cid) for v in value]
    if isinstance(value,dict):return {k:substitute(v,cid) for k,v in value.items()}
    return value
def apply_effect(expected,effect):
    if not effect:return
    tenant=effect["tenant"];key=effect["key"];id_=oid(tenant,key);kind=effect["type"]
    if kind=="create":
        sku=effect["sku"];qty=effect["qty"]
        expected["orders"][id_]={"id":id_,"tenant":tenant,"key":key,"sku":sku,"quantity":qty,"customer":effect["customer"],"status":"processing"}
        expected["reservations"][id_]={"id":id_,"tenant":tenant,"sku":sku,"qty":qty,"state":"active"}
        expected["stock"][sku]["available"]-=qty
    elif kind=="compensated":
        expected["reservations"][id_]={"id":id_,"tenant":tenant,"sku":effect["sku"],"qty":effect["qty"],"state":"released"}
    elif kind=="cancel":
        row=expected["reservations"][id_]
        expected["stock"][row["sku"]]["available"]+=row["qty"]
        row["state"]="released";expected["orders"][id_]["status"]="cancelled"
    else:raise ValueError("unknown effect")
def invariant(state):
    stock_ok=all(s["available"]>=0 and s["available"]+sum(r["qty"] for r in state["reservations"].values() if r["sku"]==sku and r["state"]=="active")==s["initial"] for sku,s in state["stock"].items())
    no_orphans=all(r["id"] in state["orders"] and state["orders"][r["id"]]["status"]=="processing" for r in state["reservations"].values() if r["state"]=="active")
    matching=all((r:=state["reservations"].get(id_)) and r["tenant"]==o["tenant"] and r["sku"]==o["sku"] and r["qty"]==o["quantity"] and r["state"]==("active" if o["status"]=="processing" else "released") for id_,o in state["orders"].items())
    return {"stock_balance":stock_ok,"no_orphan_active_reservation":no_orphans,"order_reservation_alignment":matching}
def changed(before,after):
    return {table:{k:after[table].get(k) for k in set(before[table])|set(after[table]) if before[table].get(k)!=after[table].get(k)} for table in before}
def scenario(cluster,case):
    before=snapshot(cluster);expected=copy.deepcopy(before);steps=[];checks={}
    for i,template in enumerate(case["steps"],1):
        s=substitute(template,case["id"])
        result=request(cluster,s["service"],s["method"],s["path"],s["token"],s.get("body"),s.get("key"),s.get("headers"),s.get("raw"))
        apply_effect(expected,s.get("effect"));actual=snapshot(cluster)
        checks[f"{i}_status"]=result["status"]==s["status"]
        checks[f"{i}_json"]=result["content_type"]=="application/json"
        checks[f"{i}_cross_service_state"]=actual==expected
        if s["status"]>=400:checks[f"{i}_no_private_details"]=set(result["body"])=={"code"}
        for k,v in s.get("fields",{}).items():
            if k=="items_exclude":checks[f"{i}_list_tenant_isolation"]=v not in [x["id"] for x in result["body"].get("items",[])]
            else:checks[f"{i}_field_{k}"]=result["body"].get(k)==v
        if s.get("effect",{}).get("type")=="create":checks[f"{i}_id"]=result["body"].get("id")==oid(s["effect"]["tenant"],s["effect"]["key"])
        if s["status"]==200 and s["path"].startswith("/orders/") and s["method"]=="GET":
            checks[f"{i}_exact_readback"]=result["body"]==expected["orders"].get(s["path"].split("/")[-1])
        checks.update({f"{i}_{k}":v for k,v in invariant(actual).items()})
        steps.append({"expected":s,"actual":result,"actual_delta":changed(before,actual),"expected_delta":changed(before,expected)})
    return {"steps":steps,"final_delta":changed(before,snapshot(cluster))},checks,len(steps)

def wait_for_gateway_ready(probe,timeout=30,interval=.5,now=time.monotonic,pause=time.sleep):
    """Poll real end-to-end readiness; never repeat the actual write on transient 503."""
    deadline=now()+timeout;observations=[]
    while True:
        observed=probe();observations.append(observed)
        if observed["status"]==200 and observed["body"]=={"code":"READY"}:
            return True,observations
        remaining=deadline-now()
        if remaining<=0:return False,observations
        pause(min(interval,remaining))
def recovery(cluster,case):
    dep=case["dependency"];before=snapshot(cluster);trace=[]
    cluster.stop(dep)
    try:
        trace.append(request(cluster,"gateway","GET","/ready",None))
        trace.append(request(cluster,"gateway","POST","/orders","alpha-manager",{"sku":"LAMP","quantity":1,"customer":"Recovery"},case["id"]))
    finally:cluster.start(dep)
    unchanged=snapshot(cluster)==before
    # A recovered inventory pod does not imply the order Service endpoint has
    # rejoined readiness yet. Wait for the *gateway* end-to-end contract.
    ready,polls=wait_for_gateway_ready(lambda:request(cluster,"gateway","GET","/ready",None))
    trace.extend(polls)
    retry=None
    if ready:
        retry=request(cluster,"gateway","POST","/orders","alpha-manager",{"sku":"LAMP","quantity":1,"customer":"Recovery"},case["id"])
        trace.append(retry)
    actual=snapshot(cluster);expected=copy.deepcopy(before)
    apply_effect(expected,{"type":"create","tenant":"alpha","key":case["id"],"sku":"LAMP","qty":1,"customer":"Recovery"})
    checks={"not_ready_while_down":trace[0]["status"]==503,"no_false_success":trace[1]["status"]==503,"no_write_when_down":unchanged,
            "ready_after_restart":ready,"retry_created":retry is not None and retry["status"]==201,"recovered_state":actual==expected}
    checks.update(invariant(actual))
    return {"trace":trace,"readiness_poll_count":len(polls),"readiness_budget_seconds":30,"retry_attempted":retry is not None,"final_delta":changed(before,actual)},checks,len(trace)
def concurrent_case(cluster,case):
    before=snapshot(cluster);cid=case["id"];expected=copy.deepcopy(before);trace=[]
    if case["mode"]=="same_key":
        tenant=case["tenant"];key=cid;barrier=threading.Barrier(8)
        def send(_):
            barrier.wait(timeout=3)
            return request(cluster,"gateway","POST","/orders",tenant+"-manager",{"sku":"MUG","quantity":2,"customer":"Concurrent"},key)
        with ThreadPoolExecutor(max_workers=8) as ex:trace=list(ex.map(send,range(8)))
        apply_effect(expected,{"type":"create","tenant":tenant,"key":key,"sku":"MUG","qty":2,"customer":"Concurrent"})
        checks={"one_create_seven_replays":Counter(r["status"] for r in trace)=={201:1,200:7},"one_response_id":all(r["body"].get("id")==oid(tenant,key) for r in trace)}
    else:
        barrier=threading.Barrier(2)
        def send(tenant):
            barrier.wait(timeout=3)
            return tenant,request(cluster,"gateway","POST","/orders",tenant+"-manager",{"sku":"RARE","quantity":2,"customer":"Scarce race"},cid)
        with ThreadPoolExecutor(max_workers=2) as ex:results=list(ex.map(send,["alpha","beta"]))
        trace=[x for _,x in results]
        winners=[t for t,r in results if r["status"]==201]
        checks={"one_winner":len(winners)==1 and Counter(r["status"] for r in trace)=={201:1,409:1},"loser_out_of_stock":all(r["body"]=={"code":"OUT_OF_STOCK"} for r in trace if r["status"]==409)}
        if len(winners)==1:
            winner=winners[0];apply_effect(expected,{"type":"create","tenant":winner,"key":cid,"sku":"RARE","qty":2,"customer":"Scarce race"})
            checks["race_state"]=snapshot(cluster)==expected
            trace.append(request(cluster,"gateway","POST","/orders/"+oid(winner,cid)+"/cancel",winner+"-manager",{"confirmed":True}))
            apply_effect(expected,{"type":"cancel","tenant":winner,"key":cid})
            checks["release_success"]=trace[-1]["status"]==200
    after=snapshot(cluster);checks["cross_service_state"]=after==expected;checks.update(invariant(after))
    return {"trace":trace,"expected_delta":changed(before,expected),"actual_delta":changed(before,after)},checks,len(trace)
def mutant(case,tmp):
    def exercise(mode):
        d=Path(tmp)/(case["id"]+"-"+mode)
        with Cluster(d,mode) as cluster:
            s=case["scenario"];tenant=s.rsplit("_",1)[-1];other="beta" if tenant=="alpha" else "alpha"
            before=snapshot(cluster);calls=[];expected=copy.deepcopy(before)
            def obs(method,path,token,body=None,key=None,h=None):
                res=request(cluster,"gateway",method,path,token,body,key,h);calls.append(res);return res
            key="mutation-key";p={"sku":"LAMP","quantity":2,"customer":"Mutation Test"};id_=oid(tenant,key)
            if s.startswith("cross"):
                first=obs("POST","/orders",tenant+"-manager",p,key)
                apply_effect(expected,{"type":"create","tenant":tenant,"key":key,"sku":"LAMP","qty":2,"customer":"Mutation Test"})
                result=obs("GET","/orders/"+id_,other+"-manager")
                checks={"baseline_create":first["status"]==201,"foreign_hidden":result["status"]==404 and result["body"]=={"code":"NOT_FOUND"}}
            elif s.startswith("write"):
                result=obs("POST","/orders",tenant+"-manager",p,key,{"X-Lab-Fault":"order_write_failure"})
                apply_effect(expected,{"type":"compensated","tenant":tenant,"key":key,"sku":"LAMP","qty":2,"customer":"Mutation Test"})
                checks={"error":result["status"]==503}
            elif s.startswith("failure"):
                result=obs("POST","/orders",tenant+"-manager",p,key,{"X-Lab-Fault":"inventory_failure"})
                checks={"no_false_success":result["status"]==503}
            else:
                first=obs("POST","/orders",tenant+"-manager",p,key);apply_effect(expected,{"type":"create","tenant":tenant,"key":key,"sku":"LAMP","qty":2,"customer":"Mutation Test"})
                result=obs("POST","/orders/"+id_+"/cancel",tenant+"-manager",{"confirmed":True});apply_effect(expected,{"type":"cancel","tenant":tenant,"key":key})
                checks={"created":first["status"]==201,"cancelled":result["status"]==200}
            actual=snapshot(cluster);checks["full_state"]=actual==expected;checks.update(invariant(actual))
            return {"checks":checks,"product_verdict":"PASS" if all(checks.values()) else "FAIL","trace":calls,"actual_delta":changed(before,actual),"expected_delta":changed(before,expected)}
    clean=exercise("none");fault=exercise(case["mutation"])
    return {"clean":clean,"mutant":fault},{"clean_control":clean["product_verdict"]=="PASS","mutation_detected":fault["product_verdict"]=="FAIL"},len(clean["trace"])+len(fault["trace"])
def run_case(cluster,case,tmp):
    start=time.perf_counter()
    try:
        actual,checks,n=scenario(cluster,case) if case["kind"]=="scenario" else recovery(cluster,case) if case["kind"]=="recovery" else concurrent_case(cluster,case) if case["kind"]=="concurrency" else mutant(case,tmp)
        verdict="PASS" if all(checks.values()) else "FAIL"
    except Exception as err:
        actual={"error":type(err).__name__,"detail":str(err)};checks={"execution":False};n=0;verdict="ERROR"
    return {"id":case["id"],"group":case["group"],"title":case["title"],"kind":case["kind"],"actual":actual,"checks":checks,"verdict":verdict,"actual_client_http_calls":n,"elapsed_ms":round((time.perf_counter()-start)*1000,3)}
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--output",type=Path,default=ROOT/"runs/latest");a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    rows=[]
    with tempfile.TemporaryDirectory(prefix="microservice-qa-") as tmp:
        with Cluster(Path(tmp)/"main") as cluster:
            for case in FIXTURE:
                rows.append(run_case(cluster,case,tmp))
            final_state=snapshot(cluster);final_checks=invariant(final_state)
        # Copy only synthetic subprocess logs for reproducibility; do not expose temporary DBs.
        import shutil
        logs=a.output/"logs";logs.mkdir(exist_ok=True)
        for f in Path(tmp).rglob("*.log"):shutil.copy(f,logs/(f.parent.name+"-"+f.name))
    count=Counter(r["verdict"] for r in rows);gate=count["PASS"]==len(FIXTURE) and all(final_checks.values())
    mutations=[r for r in rows if r["kind"]=="mutation"]
    summary={"project":"Microservice Quality Lab","timestamp_utc":dt.datetime.now(dt.timezone.utc).isoformat(),"python":sys.version.split()[0],"manifest_sha256":hashlib.sha256(MANIFEST.read_bytes()).hexdigest(),
             "scheduled":len(FIXTURE),"executed":len(rows),"passed":count["PASS"],"failed":count["FAIL"],"errors":count["ERROR"],
             "actual_client_http_calls":sum(r["actual_client_http_calls"] for r in rows),"mutation_cases":len(mutations),"mutations_detected":sum(r["verdict"]=="PASS" for r in mutations),
             "final_cross_service_invariants":final_checks,"automation_gate":"PASS" if gate else "BLOCKED",
             "scope":"Three independent loopback subprocesses with separate SQLite databases; actual HTTP integration. Client-facing calls counted separately from internal service calls. No containers or Kubernetes executed in this run."}
    groups={g:dict(Counter(r["verdict"] for r in rows if r["group"]==g)) for g in sorted({r["group"] for r in rows})}
    (a.output/"report.json").write_text(json.dumps({"summary":summary,"groups":groups,"cases":rows},indent=2)+"\n")
    with (a.output/"cases.csv").open("w",newline="",encoding="utf-8") as f:
        writer=csv.DictWriter(f,fieldnames=["id","group","title","kind","verdict","actual_client_http_calls","elapsed_ms"],extrasaction="ignore");writer.writeheader();writer.writerows(rows)
    suite=ET.Element("testsuite",name="Microservice logical integration matrix",tests=str(len(rows)),failures=str(count["FAIL"]),errors=str(count["ERROR"]),skipped="0")
    for r in rows:
        node=ET.SubElement(suite,"testcase",classname=r["group"],name=r["id"]+" "+r["title"],time=str(r["elapsed_ms"]/1000))
        if r["verdict"]!="PASS":ET.SubElement(node,"failure" if r["verdict"]=="FAIL" else "error",message="; ".join(k for k,v in r["checks"].items() if not v))
    ET.indent(suite);ET.ElementTree(suite).write(a.output/"junit.xml",encoding="utf-8",xml_declaration=True)
    print(json.dumps(summary,indent=2));return int(not gate)
if __name__=="__main__":raise SystemExit(main())
