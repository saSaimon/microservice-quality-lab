"""Fixed service-name/loopback probe executed in gateway container or local bridge."""
import argparse,http.client,json,time
SERVICES={"gateway":("127.0.0.1",8853),"order":("order",8852),"inventory":("inventory",8851)}
def main():
    p=argparse.ArgumentParser();p.add_argument("spec");p.add_argument("--local-port",type=int);a=p.parse_args()
    s=json.loads(a.spec);host,port=SERVICES[s["service"]]
    if a.local_port is not None:host,port="127.0.0.1",a.local_port
    headers={"Content-Type":"application/json"}
    if s.get("token") is not None:headers["Authorization"]="Bearer "+s["token"]
    if s.get("key") is not None:headers["Idempotency-Key"]=s["key"]
    headers.update(s.get("headers") or {})
    body=s.get("raw") if s.get("raw") is not None else json.dumps(s["body"]) if s.get("body") is not None else None
    conn=http.client.HTTPConnection(host,port,timeout=4);start=time.perf_counter()
    try:
        conn.request(s["method"],s["path"],body=body,headers=headers)
        response=conn.getresponse()
        result={"service":s["service"],"method":s["method"],"path":s["path"],"status":response.status,
                "body":json.loads(response.read()),"content_type":response.getheader("Content-Type"),"elapsed_ms":round((time.perf_counter()-start)*1000,3)}
    finally:conn.close()
    print(json.dumps(result))
if __name__=="__main__":main()
