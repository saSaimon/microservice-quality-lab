#!/usr/bin/env python3
"""Run all deployment-compatible original IDs against dedicated Compose/kind."""
import argparse,csv,datetime as dt,hashlib,json,sys,tempfile
from collections import Counter
from pathlib import Path
import xml.etree.ElementTree as ET
from contextlib import nullcontext
from run import Cluster,FIXTURE,MANIFEST,run_case,invariant,snapshot
from deploy.external import ExternalCluster
ROOT=Path(__file__).resolve().parent
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--mode",required=True,choices=("compose","kind","local-bridge"))
    p.add_argument("--project");p.add_argument("--context");p.add_argument("--output",type=Path,required=True);a=p.parse_args()
    selected=[c for c in FIXTURE if c["kind"]!="mutation"];excluded=[c["id"] for c in FIXTURE if c["kind"]=="mutation"]
    assert len(selected)==217 and len(excluded)==8
    a.output.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="microservice-deployment-") as tmp:
        manager=Cluster(Path(tmp)/"local") if a.mode=="local-bridge" else nullcontext(None)
        with manager as local:
            external=ExternalCluster(a.mode,a.project,a.context,local)
            initial=snapshot(external)
            if initial["orders"] or initial["reservations"]:raise RuntimeError("Refusing to run: deployment state is not fresh; use dedicated disposable fixture")
            rows=[run_case(external,c,tmp) for c in selected]
            try:final=invariant(snapshot(external))
            except Exception as err:final={"final_snapshot_available":False,"inspection_error":str(err)}
    counts=Counter(r["verdict"] for r in rows)
    scope={"compose":"Real Docker Compose container network and separate mounted SQLite volumes","kind":"Real disposable kind/Kubernetes pods and mounted PVCs","local-bridge":"Local isolated subprocesses through external JSON CLI probes and read-only DB adapters; NOT container or Kubernetes execution"}[a.mode]
    gate=counts["PASS"]==len(selected) and all(final.values())
    summary={"project":"Microservice Quality Lab deployment integration","timestamp_utc":dt.datetime.now(dt.timezone.utc).isoformat(),"python":sys.version.split()[0],"manifest_sha256":hashlib.sha256(MANIFEST.read_bytes()).hexdigest(),
        "deployment_mode":a.mode,"scope":scope,"full_catalogue":len(FIXTURE),"scheduled":len(selected),"executed":len(rows),"passed":counts["PASS"],"failed":counts["FAIL"],"errors":counts["ERROR"],
        "not_scheduled_local_mutation_cases":len(excluded),"excluded_case_ids":excluded,"actual_client_http_calls":sum(r["actual_client_http_calls"] for r in rows),"final_cross_service_invariants":final,"automation_gate":"PASS" if gate else "BLOCKED"}
    groups={g:dict(Counter(r["verdict"] for r in rows if r["group"]==g)) for g in sorted({r["group"] for r in rows})}
    (a.output/"report.json").write_text(json.dumps({"summary":summary,"groups":groups,"cases":rows},indent=2)+"\n")
    with (a.output/"cases.csv").open("w",newline="",encoding="utf-8") as f:
        writer=csv.DictWriter(f,fieldnames=["id","group","title","kind","verdict","actual_client_http_calls","elapsed_ms"],extrasaction="ignore");writer.writeheader();writer.writerows(rows)
    suite=ET.Element("testsuite",name="Microservice "+a.mode+" integration cases",tests=str(len(rows)),failures=str(counts["FAIL"]),errors=str(counts["ERROR"]),skipped="0")
    for r in rows:
        node=ET.SubElement(suite,"testcase",classname=r["group"],name=r["id"]+" "+r["title"],time=str(r["elapsed_ms"]/1000))
        if r["verdict"]!="PASS":ET.SubElement(node,"failure" if r["verdict"]=="FAIL" else "error",message="; ".join(k for k,v in r["checks"].items() if not v))
    ET.indent(suite);ET.ElementTree(suite).write(a.output/"junit.xml",encoding="utf-8",xml_declaration=True)
    print(json.dumps(summary,indent=2));return int(not gate)
if __name__=="__main__":raise SystemExit(main())
