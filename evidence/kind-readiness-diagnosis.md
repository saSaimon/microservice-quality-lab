# Hosted kind readiness regression — diagnosis

Observed GitHub Actions run 53061054014, commit ba73da2, full deployment-compatible matrix:
217 scheduled/executed, 216 passed, 1 failed, 0 execution errors, gate BLOCKED.

The failed case was **MSQ-213**, inventory dependency stopped/restarted.

| Actual phase in archived report | HTTP | Code |
|---|---:|---|
| Gateway readiness while inventory stopped | 503 | NOT_READY |
| Order attempt while dependency stopped | 503 | RECOVERY_REQUIRED |
| Immediate gateway readiness after inventory restart | 503 | NOT_READY |
| Immediate retry despite non-ready gateway | 503 | DEPENDENCY_UNAVAILABLE |

The down-phase no-write check passed. There were no final persisted deltas and all three cross-service invariants passed; recovered state and retry failed because the gateway was not yet ready. The result is consistent with readiness/Service endpoint propagation after the inventory Deployment becomes available. The archived run does not establish a precise endpoint-controller delay.

## Fix

The recovery scenario now waits for the actual gateway end-to-end readiness contract (HTTP 200, exact READY body), with a bounded 30-second polling budget and 0.5-second interval. Every real HTTP readiness observation is retained in the case trace and HTTP call count. The order write is attempted once, only after confirmed readiness; if readiness does not recover the case still fails and no retry is sent. This is not a blanket retry, timeout suppression, service behavior change, or case count adjustment.

Four deterministic readiness-helper tests cover immediate readiness, 503→503→200 transition, expiry, and a 200 response with the wrong body. Tests pass on Python 3.14.11 and 3.15.3. Both complete standalone matrices passed again, 225/225, with the original manifest hash and unchanged 217 deployable IDs. No fresh hosted result is claimed until rerun.

A new manual workflow dispatch on the updated commit is required; rerunning the old run would execute the old source.

## Verified fresh hosted retest

Corrected source ed0e9d9, [run 53068529273](https://github.com/saSaimon/microservice-quality-lab/actions/runs/53068529273), 217/217 exact IDs and JUnit; 434 actual HTTP steps. MSQ-213 observed gateway /ready 503, 503, 200 READY after restart, then exactly one POST 201. All nine specific checks and three final cross-service invariants passed. The old 216/217 result remains immutable. Separate Compose retest executed the same 217 cases, 432 calls, all pass, with immediate recovery on its first readiness poll. [Verified original retest artifact](hosted-kind-recovery-53068529273/verification.json). This verifies a test boundary correction, not an application/service code fix.
