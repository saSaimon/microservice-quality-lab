# Microservice Quality Lab

An independent synthetic multi-service QA and distributed-state learning application. Actual three-process HTTP integration verifies gateway role/tenant security, separate order/inventory SQLite state, stock reservation/release, idempotency, dependency failures, compensation, readiness and recovery. No proprietary source, real credentials, external service or paid API is used.

## Architecture

```text
Fictional client
   |
   v  authenticated tenant + role
Gateway :8853
   |
   v  internal fixture header + tenant
Order service :8852  ----> Orders SQLite
   |
   v  reserve / release / reconcile over HTTP
Inventory service :8851  -> Inventory SQLite
```

Each service is a separate Python process; each stateful service owns its own DB. The integration runner starts disposable services on isolated ephemeral loopback ports, independently queries actual SQLite databases and stops only its own processes. The order coordinator checks reservation failures and explicitly compensates if a controlled write fails. Gateway readiness reflects order readiness, which checks inventory health.

## Actual standalone run

Python 3.14 or 3.15, standard library only.

```bash
python3.15 run.py --output runs/repro
python3.15 render_report.py runs/repro/report.json --output runs/repro/index.html
open runs/repro/index.html
```

Case manifest: [fixtures/matrix.json](fixtures/matrix.json). Regenerate with python3.15 -m tests.build_matrix. Each stable MSQ case declares independent response/status/stock effects and verifies actual HTTP response, exact content, full before/after database differences and global invariants. A test case may contain several HTTP calls; neither steps nor repeated runtimes inflate logical counts.

| Runtime | Unique scheduled / executed | Passed | Failed / errors | Actual client-facing HTTP steps | Mutations detected |
|---|---:|---:|---:|---:|---:|
| Python 3.15.3 | 225 / 225 | 225 | 0 | 456 | 8/8 |
| Python 3.14.11 | 225 / 225 | 225 | 0 | 456 | 8/8 |

Both runs passed the controlled automation gate. Three final independent cross-service invariants passed: stock balance, no orphan active reservations, matching order/tenant/SKU/quantity/reservation state. Eight separate controlled regressions are retained as mutant product failures: cross-tenant leak, false success, no compensation after failed local write, and cancellation without inventory release.

Measured concurrency: two 8-thread same-key cases (one create and seven replay responses per tenant), plus two tenants competing for the last two scarce units (one accepted, one out-of-stock; cancellation restores stock). These are bounded correctness probes, not throughput or SLA claims.

Actual dependency tests intentionally stop inventory/order subprocesses, verify gateway readiness becomes unavailable and no new state is written, then restart and retry. Controlled timeouts before and after inventory commit are real delayed HTTP behavior. Ambiguous response plus compensating release prevents an orphan active reservation under those injected conditions.

## Contract and scope

See [contracts.md](contracts.md). Fictional bearer tokens permit alpha/beta manager/viewer; manager can create/cancel and both roles can read only their tenant. Gateway enforces role, order service scopes tenant, and internal endpoints require the demo-only header. No real security mechanism is claimed.

## Docker Compose learning deployment (hosted smoke executed)

Docker CLI is unavailable on the local machine used for the measured standalone matrix. The [compose.yaml](compose.yaml) defines three containers, health checks, dedicated internal network, independent named SQLite volumes, no published host ports and no real secrets. [Dockerfile](Dockerfile) contains only synthetic service code and smoke tooling.

On a machine with Docker Compose, use a dedicated disposable project:

```bash
docker compose -p microservice-qa-demo up --build -d --wait
docker compose -p microservice-qa-demo exec -T gateway python -m deploy.compose_smoke
docker compose -p microservice-qa-demo down
```

The smoke runs from the gateway container using actual service DNS. The manifests were parsed as YAML and checked with ten local structural assertions ([static evidence](evidence/deployment-static.json)); this is not Docker/cluster validation. The smoke script itself was **verified against local standalone subprocesses** with six passed checks and ten HTTP calls; this is [local-smoke.json](evidence/local-smoke.json), **not a Docker execution result**. [Hosted CI run 53056178211](https://github.com/saSaimon/microservice-quality-lab/actions/runs/53056178211) completed successfully for both standalone runtimes and actual Compose. The separate [Docker smoke artifact](evidence/hosted-compose-53056178211.json) records 6/6 checks and 10 actual HTTP calls from the gateway container over service DNS; it is not the full 225-case matrix inside containers.

## Kubernetes learning deployment (hosted disposable smoke executed)

[deploy/kubernetes.yaml](deploy/kubernetes.yaml) defines a dedicated namespace, single-replica deployments and ClusterIP services, separate disposable emptyDir state, liveness and readiness probes. Local kubectl/kind are unavailable. The manifests are not a production deployment and require an isolated disposable kind cluster and loaded local image. Example setup only:

```bash
docker build -t microservice-quality-lab:local .
kind create cluster --name microservice-qa-demo
kind load docker-image microservice-quality-lab:local --name microservice-qa-demo
kubectl --context kind-microservice-qa-demo apply -f deploy/kubernetes.yaml
kubectl --context kind-microservice-qa-demo -n microservice-quality-lab rollout status deployment/inventory
kubectl --context kind-microservice-qa-demo -n microservice-quality-lab rollout status deployment/order
kubectl --context kind-microservice-qa-demo -n microservice-quality-lab rollout status deployment/gateway
kubectl --context kind-microservice-qa-demo -n microservice-quality-lab exec deployment/gateway -- python -m deploy.compose_smoke
```

These commands were not run on the local Mac. A separate [hosted kind smoke 53056401874](https://github.com/saSaimon/microservice-quality-lab/actions/runs/53056401874) actually created an isolated disposable cluster, loaded the synthetic image, observed all three deployments ready and ran 6/6 in-pod DNS/HTTP checks (10 client steps) before deleting that cluster. [Ready evidence](evidence/hosted-kind-53056401874-ready.txt) · [Actual smoke artifact](evidence/hosted-kind-53056401874.json). This is a narrow learning smoke, not a full 225-case cluster matrix, production deployment, or prior professional Kubernetes operation.

## Evidence and limitations

- [HTML case-level evidence](evidence/index.html) · [JSON](evidence/report.json) · [logical JUnit](evidence/junit.xml) · [CSV](evidence/cases.csv)
- [Python 3.14 rerun](evidence/report-python314.json) · [JUnit](evidence/junit-python314.xml)
- [Local smoke script evidence](evidence/local-smoke.json)

The synthetic coordinator is single-process and serializes writes with an in-process lock. The tests explicitly validate controlled compensation/failure cases, not an atomic distributed transaction. Abrupt crash between reservation and order commit, prolonged inventory outage during compensation and multi-replica races require durable saga/reconciliation/outbox, retry policies and production-grade storage/authentication. An unreconciled dependency returns RECOVERY_REQUIRED, not false success. No production privacy, performance, durability or deployment certification. Separate narrow Docker Compose and disposable kind Kubernetes smokes are verified by their linked hosted artifacts. The full 225-case suite is a standalone loopback integration matrix, not a container or cluster matrix.
