# Security and Tenant Isolation Evidence

## Verified in the local SQLite application

Two synthetic patient accounts were created in an isolated disposable database.

| Scenario | Observed result | Status |
|---|---|---|
| Authenticated patient updates own profile | HTTP 200; own value could be read back. | PASS for this local case |
| Patient B reads Patient A profile by ID | HTTP 403. | PASS for this local case |
| Patient B updates Patient A profile by ID | HTTP 403. | PASS for this local case |
| Patient A reads profile after Patient B's denied update | Original synthetic value remains. | PASS for this local case |
| Unauthenticated profile read | HTTP 401. | PASS for this local case |
| Doctor opens owner-only Corporate page | HTTP 403. | PASS for this local case |
| Synthetic owner opens Corporate page | HTTP 200. | PASS for this local case |

The labels above apply only to these narrowly exercised SQLite authorization cases, not to application-wide security acceptance.

## Durable execution evidence fix

The current specialist routes create a shared `agent_tasks` row before care-chain preparation/advisory work and before invoking registered specialist tools. Tests assert the row is `running` when both the care-chain and tool dispatcher begin, then independently read back the terminal/waiting task, bounded `tool_execution_trace` evidence, SHA-256 pointer and `source_verified=false`. Tool payloads are not copied into the task metadata/evidence summary. An injected timeout leaves a durable failed task and does not report completion. Booking discovery remains `waiting_human` and creates no appointment before explicit patient confirmation.

Reproduction:

The reproducible command and exact result are listed in [END_TO_END_TEST_RESULTS.md](END_TO_END_TEST_RESULTS.md): 28 passed, exit code 0, including these tests and legacy specialist coverage.

## Not verified / must remain gated

- PostgreSQL roles, actor assertion binding, RLS, database-backed cross-tenant CRUD, GUC forgery, role escalation, service-role separation, revocation and replay resistance: NOT VERIFIED. No disposable PostgreSQL server was available. RLS remains disabled.
- Cross-organization hospital/clinic/lab/pharmacy boundaries and access under every consent state: NOT TESTED.
- CSRF/XSS, upload malware, webhook signatures, rate limits, backup encryption, restore integrity, secret rotation, retention/deletion and production session hardening: NOT comprehensively tested in this acceptance run.
- No production persistence flag or security flag was enabled; no production database was contacted.

## Required next security gate

Provision an explicitly disposable non-production PostgreSQL target, identify it in the run record, then run fresh install, ordered migration, upgrade, rollback/recovery, transaction restart, positive/negative cross-tenant CRUD, unauthenticated actor, mutable-GUC forgery, revoked/expired assertion, role escalation and service-role tests. Review each table policy and grant before adding any RLS-enabling migration. Keep production RLS flags disabled until all checks pass on that target.
