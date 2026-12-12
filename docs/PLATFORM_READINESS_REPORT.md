# Platform Readiness Report — PostgreSQL Foundation Milestone

## Scope and implementation status

Branch: `codex/zendoc-unified-platform-20261212`  
Starting commit: `93059a6d9f6ad5e077f784e0f311c26541f9c9e8`  
Worktree: `C:\Users\SAMSUNG USER\.codex\worktrees\zendoc-unified-platform-20261212\zendoc`

This milestone adds a schema-only PostgreSQL bootstrap covering the captured legacy tables and declared pgvector table; a server HMAC actor assertion bound to backend PID and transaction id; separate migration/schema/identity/runtime role expectations; a complete table candidate map; and a common task dependency/evidence/event journal shared by healthcare and Corporate tasks. Existing domain engines, routes, approvals, and clinical permissions remain authoritative.

| Measure | Status | Basis |
| --- | ---: | --- |
| Schema artifact implementation | 100% | 186 captured SQLite schemas plus the PostgreSQL-only embedding schema are represented across V0000–V0006; 260 captured indexes and 339 FK edges are inventoried. This measures artifacts, not successful PostgreSQL execution. |
| Shared execution implementation | 80% | Durable dependencies, cycle checks, status transitions, retries, timeout review, idempotency, cancellation requests, evidence references, events and stale recovery are implemented. A distributed production worker and transactionally verified domain-wide scheduler remain future work. |
| PostgreSQL integration verification | 0% | No PostgreSQL target was identified; no migration, role or persistence test ran against PostgreSQL. |
| Tenant security verification | 0% | No RLS policy is enabled. Positive/negative database tenant tests and a reviewed policy for each table remain blocked. |
| PostgreSQL end-to-end verification | 0% | No real PostgreSQL-backed application journey was run. Local SQLite tests do not count toward this measure. |

The table-by-table RLS candidate inventory is [POSTGRESQL_TENANT_POLICY_MATRIX.md](POSTGRESQL_TENANT_POLICY_MATRIX.md). It is not an approved policy set. All application tables remain RLS off and runtime application-table grants remain absent in the bootstrap.

## Worktree and recovery

The integration branch began at the requested `93059a6d…` commit. The reviewed schema-capture change is `164dd0f4053da1f13f21bcdd2a461a8b4b55281e`; its recovery bundle is `C:\Users\SAMSUNG USER\Documents\Codex\2026-12-12\files-pasted-by-the-user-zendoc\outputs\cross-worktree-checkpoints\unified-autonomous-execution-20261212\pg-foundation-start-164dd0f.bundle`. The PostgreSQL foundation and execution journal are committed at `9bc68d92b0bf56aba05877e5bc74627b7856a781` on `codex/zendoc-unified-platform-20261212`. Original implementation worktrees and their branches were not modified.

Concurrent visual edits remain uncommitted in the integration worktree and are outside this milestone commit: `templates/base.html`, `templates/connected_care.html`, `templates/fitness_progress.html`, `templates/inbox.html`, `templates/network_site.html`, `templates/trust_center.html`, `static/design-system.css`, `docs/LIGHT_MODE_AUDIT.md`, and `docs/audit/`. They were preserved as found. Original branches/worktrees remain outside the patch scope.

## Test evidence

Run location: the integration worktree above, branch `codex/zendoc-unified-platform-20261212`. The full run began at HEAD `164dd0f4053da1f13f21bcdd2a461a8b4b55281e` with the milestone source and test changes that were then committed as `9bc68d92b0bf56aba05877e5bc74627b7856a781`. Concurrent visual edits were also present during that run, so this full-suite result is a worktree result rather than a clean-commit checkout. The header test accepts both the original and concurrently edited search placeholder. A focused run was repeated after commit on the exact `9bc68d9` HEAD.

Full regression:

```text
python -m pytest -q
```

Result: **1,615 passed in 2,654.91s; exit code 0**. Captured output: `C:\Users\SAMSUNG USER\Documents\Codex\2026-12-12\files-pasted-by-the-user-zendoc\outputs\postgres-foundation-full-suite-20261212.log`.

Focused migration, identity, execution, and previously failing test areas:

```text
python -m pytest -q tests/test_corporate_os_v1.py::test_retry_uses_bounded_backoff_and_never_reports_accepted_as_success tests/test_premium_shell_connect_v1.py::test_patient_header_is_grouped_and_universal_search_is_first_class tests/test_shared_execution_journal_v1.py tests/test_unified_execution_service_v1.py tests/test_supabase_postgres_integration_v1.py tests/test_postgres_foundation_v1.py tests/test_database_reliability_v1.py tests/test_legacy_schema_inventory_v1.py
```

Result on exact HEAD `9bc68d92b0bf56aba05877e5bc74627b7856a781`: **60 passed in 28.22s; exit code 0**. This command uses PostgreSQL fakes and temporary SQLite databases. Neither local test result proves PostgreSQL SQL execution, roles, durability or RLS. No live deployment or external healthcare integration was tested in this milestone.

## Database verification blocker

The environment has no `psql`, `postgres`, `pg_ctl`, Docker/Podman executable or positively identified disposable PostgreSQL database. No database URL was read or used. PostgreSQL integration, role, identity, migration-upgrade/rollback/restart and tenant-isolation results are therefore **blocked**, not passed.

The exact safe verification sequence and required environment guard are in [POSTGRESQL_SCHEMA_FOUNDATION.md](POSTGRESQL_SCHEMA_FOUNDATION.md). In short: provision an explicitly disposable non-production target with `pgcrypto` and `pgvector`, record its project ref and database name, run the read-only inventory, confirm the catalog and migration ledger, bootstrap roles without committed passwords, apply V0000–V0006 as `zendoc_migrator`, verify catalog and persistence, test signed-identity edge cases, then add policies only in a separately reviewed migration after tenant tests are available. Do not set `POSTGRES_RLS_ENFORCED=1` at this stage.

## Remaining blockers

- Execute and inspect V0000–V0006 against a disposable PostgreSQL instance. Static tests do not validate PostgreSQL parser behavior or provider role constraints.
- Resolve whether the target provider exposes `pgcrypto public.hmac(bytea,bytea,text)` and `public.vector`; the migrations deliberately fail if those prerequisites are missing.
- Provision and rotate an HMAC key through an approved secure channel, then verify valid, invalid, expired, replayed and revoked actor behavior using `zendoc_runtime`.
- Review every route, query, job, organization membership and patient-consent path against all 187 schemas. Convert the candidate matrix to an approved per-table policy catalog.
- Add FORCE RLS policies and runtime grants in new migrations only after database-backed cross-tenant CRUD denial, unauthenticated access, GUC forgery, role escalation and service boundary tests pass.
- Run upgrade, rollback, restart persistence and application end-to-end tests on the same disposable target. V0000 and data-bearing down migrations intentionally refuse destructive rollback.
- Existing PostgreSQL databases with an earlier V0001+ migration ledger need read-only catalog reconciliation because V0000 cannot be inserted before applied migrations and the V0002 checksum changed to remove its premature synthetic RLS policy.

## Recovery

The committed milestone is isolated to the approved integration branch. Create and verify a new recovery bundle without replacing earlier checkpoints:

```powershell
git bundle create <new-checkpoint.bundle> refs/heads/codex/zendoc-unified-platform-20261212
git bundle verify <new-checkpoint.bundle>
```

To recover a deleted integration checkout, clone the bundle to a new path and checkout `codex/zendoc-unified-platform-20261212`. Keep the original worktrees and checkpoint bundles untouched. To undo a migration in a disposable database, use `python scripts/database_migrations.py rollback <version>` only after verifying the exact target, making a pre-change database snapshot, checking the migration ledger, and reviewing that migration’s down file. Data-bearing rollback guards may refuse by design; restore the database snapshot instead of bypassing them.

## Full-platform acceptance extension — 2026-12-12

This is a later acceptance worktree update; it does not rewrite or combine the earlier PostgreSQL milestone's test counts.

- Starting branch/HEAD: `codex/zendoc-unified-platform-20261212` / `8c317d5648e78f8f803e23a69eb849694485c3a1`.
- The specialist Agent OS routes were changed so one shared task row is created and marked running before care-chain/advisory preparation and specialist tools. Bounded tool names/status/attempts/duration, a correlation ID and trace digest are stored; tool result payloads are omitted and the evidence remains explicitly `source_verified=false`. Failure is durable and not presented as success. Booking remains at the patient human gate.
- Current focused command `python -m pytest tests/test_specialist_durable_dispatch_v1.py tests/test_specialist_workflow_persistence_v1.py tests/test_specialist_agent_os_v1.py tests/test_unified_execution_service_v1.py tests/test_shared_execution_journal_v1.py -q`: **28 passed in 16.76 seconds, exit 0**.
- Current route regression `python -m pytest tests/test_specialist_agent_os_browser_persistence_v1.py tests/test_specialist_agent_os_v1.py tests/test_specialist_workflow_persistence_v1.py -q`: **14 passed in 19.99 seconds, exit 0**. This overlaps the 28-test command; counts are not additive.
- Final isolated durable-dispatch tests `python -m pytest tests/test_specialist_durable_dispatch_v1.py -q`: **4 passed in 2.91 seconds, exit 0**, including correlated event read-back and bounded retry/degradation evidence.
- Final syntax check `python -m py_compile zendoc/agent_task_engine.py zendoc/specialist_orchestrator.py zendoc/specialist_workflow_store.py zendoc/specialist_agent_routes.py tests/test_specialist_durable_dispatch_v1.py scripts/capture_local_specialist_evidence.py scripts/generate_acceptance_evidence_docs.py`: exit 0. The later isolated durable-dispatch run passed 4 tests as listed above.
- A separate `python -m pytest -q` run completed on the earlier task-before-tools implementation before care-chain preparation moved behind task creation: **1,618 passed in 1,923.79 seconds, exit 0**. It started at HEAD `8c317d5648e78f8f803e23a69eb849694485c3a1` plus the initial uncommitted task-before-tools patch and its first three tests. It does not include later care-chain ordering/retry-evidence refinements and is not final full-suite evidence for the current source. Log: `outputs/acceptance/full-suite-20261212.log`.
- A final current-source capture independently read back HealthMemoryAgent task `1`, evidence `1`, correlation `8be0e013e6854902b31aab855e740fda`, both local tools, and persisted `agent.plan.started`, `agent.tool.completed`, `agent.plan.completed` events; source remains explicitly unverified. See [specialist-execution-evidence.json](../outputs/acceptance/specialist-execution-evidence.json) and [ACCEPTANCE_RUN_ADDENDUM_20261212.md](ACCEPTANCE_RUN_ADDENDUM_20261212.md).
- The source-generated current ledgers enumerate 610 route declarations, 187 source-declared schema objects, 96 registered tools, 8 integration probes and 60 registered agents. They report unexecuted surfaces as NOT TESTED/BLOCKED; registry presence and route-to-test references are not acceptance proof. See [FEATURE_BY_FEATURE_ACCEPTANCE.md](FEATURE_BY_FEATURE_ACCEPTANCE.md) and [AGENT_BY_AGENT_ACCEPTANCE.md](AGENT_BY_AGENT_ACCEPTANCE.md).
- Local synthetic patient, provider-role denial and Corporate internal report exercises are partial. No screenshot, screen recording, restart verification, PostgreSQL transaction, live integration, production operation or deployment occurred. Exact boundaries are in [END_TO_END_TEST_RESULTS.md](END_TO_END_TEST_RESULTS.md), [REAL_USER_DEMONSTRATION.md](REAL_USER_DEMONSTRATION.md), [SECURITY_AND_TENANT_ISOLATION_RESULTS.md](SECURITY_AND_TENANT_ISOLATION_RESULTS.md), [EXTERNAL_INTEGRATION_VERIFICATION.md](EXTERNAL_INTEGRATION_VERIFICATION.md), and [PRODUCTION_READINESS_REPORT.md](PRODUCTION_READINESS_REPORT.md).

The earlier PostgreSQL milestone percentages above are scoped artifact measures, not current full-platform acceptance rates. The platform is not production-ready.
