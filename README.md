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
python3.15 run_deployment.py --mode compose --project microservice-qa-demo --output runs/compose-full
docker compose -p microservice-qa-demo exec -T gateway python -m deploy.compose_smoke
docker compose -p microservice-qa-demo down -v
```

The smoke runs from the gateway container using actual service DNS. The manifests were parsed as YAML and checked with twelve local structural assertions ([static evidence](evidence/deployment-static-full.json)); this is not Docker/cluster validation. The smoke script itself was **verified against local standalone subprocesses** with six passed checks and ten HTTP calls; this is [local-smoke.json](evidence/local-smoke.json), **not a Docker execution result**. [Hosted CI run 53056178211](https://github.com/saSaimon/microservice-quality-lab/actions/runs/53056178211) completed successfully for both standalone runtimes and actual Compose. The separate [Docker smoke artifact](evidence/hosted-compose-53056178211.json) records 6/6 checks and 10 actual HTTP calls from the gateway container over service DNS; it is not the full 225-case matrix inside containers.

## Kubernetes learning deployment (hosted disposable smoke executed)

[deploy/kubernetes.yaml](deploy/kubernetes.yaml) defines a dedicated namespace, single-replica deployments and ClusterIP services, separate disposable ReadWriteOnce PVCs (kind standard storage class) and liveness/readiness probes. Recreate strategy and PVCs preserve SQLite data across the tested dependency scale-down/scale-up. This is a local-learning namespace, not a production deployment. Local kubectl/kind are unavailable. The manifests are not a production deployment and require an isolated disposable kind cluster and loaded local image. Example setup only:

```bash
docker build -t microservice-quality-lab:local .
kind create cluster --name microservice-qa-demo
kind load docker-image microservice-quality-lab:local --name microservice-qa-demo
kubectl --context kind-microservice-qa-demo apply -f deploy/kubernetes.yaml
kubectl --context kind-microservice-qa-demo -n microservice-quality-lab rollout status deployment/inventory
kubectl --context kind-microservice-qa-demo -n microservice-quality-lab rollout status deployment/order
kubectl --context kind-microservice-qa-demo -n microservice-quality-lab rollout status deployment/gateway
python3.15 run_deployment.py --mode kind --context kind-microservice-qa-demo --output runs/kind-full
kind delete cluster --name microservice-qa-demo
```

These commands were not run on the local Mac. A separate [hosted kind smoke 53056401874](https://github.com/saSaimon/microservice-quality-lab/actions/runs/53056401874) actually created an isolated disposable cluster, loaded the synthetic image, observed all three deployments ready and ran 6/6 in-pod DNS/HTTP checks (10 client steps) before deleting that cluster. [Ready evidence](evidence/hosted-kind-53056401874-ready.txt) · [Actual smoke artifact](evidence/hosted-kind-53056401874.json). This is a narrow learning smoke, not a full 225-case cluster matrix, production deployment, or prior professional Kubernetes operation.

## Full deployment integration adapter

The original 225-case catalogue is reused rather than duplicated. **217 case IDs are deployable** (auth, validation, stock, cancellation, dependency timeout/compensation, concurrency, actual dependency stop/restart and internal boundary tests); 8 separate intentional service-mutation cases remain in the local standalone runner (MSQ-218 through MSQ-225). They are not scheduled or presented as container passes. Compose/kind reports contain a 217-case JUnit and explicit excluded ID list.

The adapter executes actual source requests using a fixed service-name probe inside the gateway container/pod; it independently reads SQLite data through read-only CLI inspectors inside each owning service. It refuses non-fresh deployment state and only accepts dedicated microservice-ci-* or microservice-qa-* project/context names. Recovery checks persisted state after actual dependency restart and before retry; no mutation or external service is involved.

The full external protocol was verified locally against real isolated **subprocesses** using local bridge mode: 217/217 PASS, 432 actual HTTP calls and all final state invariants true. This verifies CLI/probe/oracle logic, not deployment runtime support.

```bash
python3.15 run_deployment.py --mode local-bridge --output runs/bridge
```

[Actual local adapter evidence](evidence/deployment-local-bridge/index.html) · [JSON](evidence/deployment-local-bridge/report.json) · [Junit](evidence/deployment-local-bridge/junit.xml). Compose and kind actual full results remain pending hosted execution.

## Evidence and limitations

- [HTML case-level evidence](evidence/index.html) · [JSON](evidence/report.json) · [logical JUnit](evidence/junit.xml) · [CSV](evidence/cases.csv)
- [Python 3.14 rerun](evidence/report-python314.json) · [JUnit](evidence/junit-python314.xml)
- [Local smoke script evidence](evidence/local-smoke.json)

The synthetic coordinator is single-process and serializes writes with an in-process lock. The tests explicitly validate controlled compensation/failure cases, not an atomic distributed transaction. Abrupt crash between reservation and order commit, prolonged inventory outage during compensation and multi-replica races require durable saga/reconciliation/outbox, retry policies and production-grade storage/authentication. An unreconciled dependency returns RECOVERY_REQUIRED, not false success. No production privacy, performance, durability or deployment certification. Separate narrow Docker Compose and disposable kind Kubernetes smokes are verified by their linked hosted artifacts. The full 225-case suite is a standalone loopback integration matrix, not a container or cluster matrix.

## Actual hosted deployment matrix execution

- [Docker Compose 53061053755](https://github.com/saSaimon/microservice-quality-lab/actions/runs/53061053755): 217/217 deployment-compatible IDs, 432 HTTP calls, all invariants true. [Verified artifact](evidence/hosted-compose-full-53061053755/). The eight standalone-only fault mutations remain excluded.
- [Disposable kind 53061054014](https://github.com/saSaimon/microservice-quality-lab/actions/runs/53061054014): 216/217, MSQ-213 not yet ready after dependency restart. [Original failed artifact](evidence/hosted-kind-full-53061054014/) and [diagnosis](evidence/kind-readiness-diagnosis.md). Bounded end-to-end readiness polling correction locally verified; new hosted proof pending.

### Actual corrected readiness retest

Both complete 217-case deployment matrices passed on corrected source ed0e9d9: [Compose 53068528680](https://github.com/saSaimon/microservice-quality-lab/actions/runs/53068528680), 432 HTTP steps; [kind 53068529273](https://github.com/saSaimon/microservice-quality-lab/actions/runs/53068529273), 434 steps. In MSQ-213 the restarted kind dependency left gateway readiness at 503 twice, then 200 READY; one subsequent POST returned 201 and independent state was reconciled. Prior failed run remains preserved. [Compose retest evidence](evidence/hosted-compose-recovery-53068528680/) · [kind retest evidence](evidence/hosted-kind-recovery-53068529273/). No production claim.
