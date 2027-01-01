# YAML/static configuration checks only. Not docker compose/kubectl validation or runtime proof.
require "yaml"
require "json"
require "time"
root = File.expand_path("..", __dir__)
compose = YAML.load_file(File.join(root,"compose.yaml"))
k8s = YAML.load_stream(File.read(File.join(root,"deploy/kubernetes.yaml")))
workflow = YAML.load_file(File.join(root,".github/workflows/quality.yml"))
svcs = compose.fetch("services")
checks = {}
checks["three_compose_services"] = svcs.keys.sort == %w[gateway inventory order]
checks["internal_network"] = compose.fetch("networks").fetch("quality-lab").fetch("internal") == true &&
  svcs.values.all? { |s| s["networks"] == ["quality-lab"] }
checks["no_host_ports"] = svcs.values.all? { |s| !s.key?("ports") }
checks["independent_volumes"] = svcs["inventory"]["volumes"] == ["inventory-data:/data"] &&
  svcs["order"]["volumes"] == ["order-data:/data"] && !svcs["gateway"].key?("volumes")
checks["readiness_checks"] = svcs.values.all? { |s| s.fetch("healthcheck").fetch("test").last.include?("/ready") }
checks["dependencies_wait_for_health"] = svcs["order"]["depends_on"]["inventory"]["condition"] == "service_healthy" &&
  svcs["gateway"]["depends_on"]["order"]["condition"] == "service_healthy"
checks["kube_dedicated_namespace"] = k8s.first["kind"] == "Namespace" && k8s.first["metadata"]["name"] == "microservice-quality-lab" &&
  k8s.drop(1).all? { |x| x["metadata"]["namespace"] == "microservice-quality-lab" }
deployments = k8s.select { |x| x["kind"] == "Deployment" }
services = k8s.select { |x| x["kind"] == "Service" }
checks["kube_three_disposable_service_pairs"] = deployments.size == 3 && services.size == 3 && services.all? do |svc|
  dep = deployments.find { |d| d["metadata"]["name"] == svc["metadata"]["name"] }
  tmpl = dep["spec"]["template"]
  port = tmpl["spec"]["containers"][0]["ports"][0]["containerPort"]
  dep["spec"]["replicas"] == 1 && dep["spec"]["selector"]["matchLabels"] == svc["spec"]["selector"] &&
    tmpl["metadata"]["labels"] == svc["spec"]["selector"] && svc["spec"]["ports"][0]["targetPort"] == port &&
    !svc["spec"].key?("type") && !svc["spec"].key?("externalIPs")
end
claims=k8s.select { |x| x["kind"]=="PersistentVolumeClaim" }
checks["kube_independent_persistent_claims"] = claims.map { |x| x["metadata"]["name"] }.sort == %w[inventory-data order-data] &&
  deployments.select { |d| d["metadata"]["name"] != "gateway" }.all? do |dep|
    dep["spec"]["strategy"]["type"]=="Recreate" && dep["spec"]["template"]["spec"]["volumes"][0]["persistentVolumeClaim"]["claimName"] == dep["metadata"]["name"]+"-data"
  end
checks["kube_probes_and_local_image"] = deployments.all? do |dep|
  c = dep["spec"]["template"]["spec"]["containers"][0]
  c["readinessProbe"]["httpGet"]["path"] == "/ready" && c["livenessProbe"]["httpGet"]["path"] == "/health" &&
    c["imagePullPolicy"] == "Never"
end
steps = workflow.fetch("jobs").fetch("compose-integration").fetch("steps")
commands = steps.map { |s| s["run"] }.compact.join("\n")
checks["hosted_compose_smoke_command"] = commands.include?('docker compose -p "$PROJECT" up --build -d --wait') &&
  commands.include?('docker compose -p "$PROJECT-smoke" up -d --wait') &&
  commands.include?('docker compose -p "$PROJECT-smoke" exec -T gateway python -m deploy.compose_smoke') &&
  commands.include?('docker compose -p "$PROJECT-smoke" down -v') &&
  commands.include?('docker compose -p "$PROJECT" down -v') && commands.include?('run_deployment.py --mode compose')
kcommands=workflow.fetch("jobs").fetch("kind-integration").fetch("steps").map { |x| x["run"] }.compact.join("\n")
checks["hosted_kind_matrix_and_cleanup"] = kcommands.include?('kind create cluster --name "$CLUSTER"') && kcommands.include?('run_deployment.py --mode kind') && kcommands.include?('kind delete cluster --name "$CLUSTER"')
result={ "timestamp_utc"=>Time.now.utc.iso8601,"scope"=>"Ruby YAML parse and structural assertions only; no Docker, kubectl, kind or hosted execution.","checks"=>checks,"gate"=>checks.values.all? ? "PASS" : "BLOCKED" }
puts JSON.pretty_generate(result)
exit(checks.values.all? ? 0 : 1)
