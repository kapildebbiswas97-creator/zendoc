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

The integration branch began clean at the requested `93059a6d…` commit. A reviewed capture change was committed as `164dd0f4053da1f13f21bcdd2a461a8b4b55281e` and verified as a Git recovery bundle before this milestone work. Original implementation worktrees and their existing bundles were not modified.

Before handoff, save the completed changes in a new Git commit and verified bundle. Until then, the current work is uncommitted on the integration worktree only. The original branches/worktrees remain outside the patch scope.

## Test evidence

Run location: the integration worktree above, branch `codex/zendoc-unified-platform-20261212`, with starting HEAD `164dd0f4053da1f13f21bcdd2a461a8b4b55281e` and the reviewed changes in this report. The full run also included concurrent visual edits in templates, `static/design-system.css`, and `docs/audit/`. Those files are being preserved outside this PostgreSQL milestone commit. The header test accepts both the branch's original search placeholder and the concurrent edited placeholder.

Full regression:

```text
python -m pytest -q
```

Result: **1,615 passed in 2,654.91s; exit code 0**. Captured output: `C:\Users\SAMSUNG USER\Documents\Codex\2026-12-12\files-pasted-by-the-user-zendoc\outputs\postgres-foundation-full-suite-20261212.log`.

Focused migration, identity, execution, and previously failing test areas:

```text
python -m pytest -q tests/test_corporate_os_v1.py::test_retry_uses_bounded_backoff_and_never_reports_accepted_as_success tests/test_premium_shell_connect_v1.py::test_patient_header_is_grouped_and_universal_search_is_first_class tests/test_shared_execution_journal_v1.py tests/test_unified_execution_service_v1.py tests/test_supabase_postgres_integration_v1.py tests/test_postgres_foundation_v1.py tests/test_database_reliability_v1.py tests/test_legacy_schema_inventory_v1.py
```

Result: **60 passed in 37.55s; exit code 0**. This command uses PostgreSQL fakes and temporary SQLite databases. Neither local test result proves PostgreSQL SQL execution, roles, durability or RLS. No live deployment or external healthcare integration was tested in this milestone.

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

The current worktree changes are isolated to the approved integration branch. Once committed, create a recovery bundle with:

```powershell
git bundle create <new-checkpoint.bundle> refs/heads/codex/zendoc-unified-platform-20261212
git bundle verify <new-checkpoint.bundle>
```

To recover a deleted integration checkout, clone the bundle to a new path and checkout `codex/zendoc-unified-platform-20261212`. Keep the original worktrees and checkpoint bundles untouched. To undo a migration in a disposable database, use `python scripts/database_migrations.py rollback <version>` only after verifying the exact target, making a pre-change database snapshot, checking the migration ledger, and reviewing that migration’s down file. Data-bearing rollback guards may refuse by design; restore the database snapshot instead of bypassing them.
