"""Connect existing integration runner to dedicated Compose/kind or local bridge."""
import json,re,subprocess,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
NAMESPACE="microservice-quality-lab"
class ExternalCluster:
    def __init__(self,mode,project=None,context=None,local_cluster=None):
        self.mode=mode;self.local=local_cluster
        if mode=="compose":
            if not project or not re.fullmatch(r"microservice-(?:ci|qa)-[a-z0-9][a-z0-9-]{0,50}",project):
                raise ValueError("Use isolated microservice-ci-* or microservice-qa-* Compose project")
            self.prefix=["docker","compose","-p",project,"-f",str(ROOT/"compose.yaml")]
        elif mode=="kind":
            if not context or not re.fullmatch(r"kind-microservice-(?:ci|qa)-[a-z0-9][a-z0-9-]{0,50}",context):
                raise ValueError("Use dedicated kind-microservice-ci-* or kind-microservice-qa-* context")
            self.prefix=["kubectl","--context",context,"-n",NAMESPACE]
            cluster_name=context.removeprefix("kind-")
            known=self.command(["kind","get","clusters"]).splitlines()
            if cluster_name not in known:raise ValueError("Context does not correspond to an actual local disposable kind cluster")
        elif mode!="local-bridge":raise ValueError("Unknown deployment mode")
    def command(self,cmd,timeout=90):
        p=subprocess.run(cmd,cwd=ROOT,text=True,capture_output=True,timeout=timeout)
        if p.returncode!=0:raise RuntimeError("Deployment command failed: "+p.stderr.strip()[-900:])
        return p.stdout.strip()
    def execute(self,service,args,timeout=90):
        if self.mode=="compose":cmd=self.prefix+["exec","-T",service,"python"]+args
        elif self.mode=="kind":cmd=self.prefix+["exec","deployment/"+service,"--","python"]+args
        else:cmd=[sys.executable]+args
        return json.loads(self.command(cmd,timeout))
    def request(self,service,method,path,token,body=None,key=None,headers=None,raw=None):
        spec={"service":service,"method":method,"path":path,"token":token,"body":body,"key":key,"headers":headers,"raw":raw}
        args=["-m","deploy.probe",json.dumps(spec,ensure_ascii=True)]
        if self.mode=="local-bridge":args+=["--local-port",str(self.local.ports[service])]
        return self.execute("gateway",args,timeout=30)
    def snapshot(self):
        state={}
        for service in ("inventory","order"):
            args=["-m","deploy.inspect_state",service]
            if self.mode=="local-bridge":args+=["--db",str(self.local.paths[service])]
            state.update(self.execute(service,args,timeout=30))
        return state
    def stop(self,name):
        if name not in ("inventory","order"):raise ValueError("Only selected dependency can be stopped")
        if self.mode=="local-bridge":self.local.stop(name);return
        if self.mode=="compose":self.command(self.prefix+["stop","-t","3",name]);return
        self.command(self.prefix+["scale","deployment/"+name,"--replicas=0"])
        for _ in range(60):
            if not self.command(self.prefix+["get","pods","-l","app="+name,"-o","name"]):return
            time.sleep(1)
        raise RuntimeError("Dependency pod did not terminate")
    def start(self,name):
        if self.mode=="local-bridge":self.local.start(name);return
        if self.mode=="compose":
            self.command(self.prefix+["start",name])
            for _ in range(60):
                try:
                    if self.request(name,"GET","/health",None)["status"]==200:return
                except (RuntimeError,ValueError):pass
                time.sleep(1)
            raise RuntimeError("Compose service health timeout")
        self.command(self.prefix+["scale","deployment/"+name,"--replicas=1"])
        self.command(self.prefix+["rollout","status","deployment/"+name,"--timeout=120s"],timeout=135)
