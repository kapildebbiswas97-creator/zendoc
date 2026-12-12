# ZENDOC Supabase PostgreSQL integration audit

**Scope:** `codex/online-ai-automation-20261211` (worktree changes based on `8d745f8`)  
**Evidence boundary:** source inspection and offline tests only. No live Supabase connection or Vercel environment was available during this audit. This document does not attest to live persistence, RLS, backups, or restore.

## 1. Architecture audit

### Database and schema

- `zendoc/db.py` is the application database layer. It declares 152 `CREATE TABLE IF NOT EXISTS` statements, creates indexes, and keeps a `schema_migrations(version, applied_at)` ledger. `init_db()` calls `migrate_schema()` and seed functions.
- The legacy schema and subsequent alterations remain embedded in Python. `zendoc/migrations/` contains an additive identity-context migration and a dedicated synthetic verification-table migration, each with paired rollback SQL. `zendoc/database_migrations.py` provides status, apply, rollback, checksum-drift checks, transaction boundaries, and an advisory lock. `scripts/database_migrations.py` requires an explicitly attested non-production target, direct connection, reviewed inventory, and an operator opt-in. It never runs from app startup. These migrations do not establish a baseline or migrate ZENDOC's full application schema.
- `zendoc/__init__.py` now skips legacy `init_db()` and `ensure_*_schema()` calls for non-test PostgreSQL connections. Existing PostgreSQL databases must already be schema-ready; an empty database intentionally fails readiness instead of being mutated at startup.
- `zendoc/postgres_backend.py` translates the SQLite-oriented DB-API subset to psycopg. It handles qmark parameters, selected SQLite DDL/date syntax, `INSERT OR IGNORE`, and a table allowlist for `RETURNING id`. PostgreSQL support is partial compatibility, not proof that all application SQL works on PostgreSQL.
- `zendoc/db.py` opens SQLite connections per Flask app context and uses a small process-local `psycopg-pool` pool for PostgreSQL. The pool has bounded checkout/connect timeouts and size, a health check on checkout, and transaction-local statement, lock, and idle-transaction timeouts. Automatic prepared statements are disabled for Supabase shared transaction pooling. Connections are rolled back before return, and request identity/settings are transaction-local. The dependency is declared but could not be installed here because package-index DNS/network access failed.
- For Vercel, the SQLite fallback path is under `/tmp`, so it is ephemeral. Production config defaults `ZENDOC_REQUIRE_DURABLE_DATABASE` to true and rejects an unverified local SQLite path when the gate is true. `.env.example` now also sets this flag to `true`; persistence verification and backup verification remain `false`.

### Persistent data stores and local-storage paths

1. **Relational application data:** SQLite in local development/tests, PostgreSQL when `DATABASE_URL` is PostgreSQL. Health records, identities, appointments, grants, tokens, audit data, care workflows, and other product records are represented in the relational schema.
2. **Request observations:** persisted in `request_observations`. `zendoc/observability.py` intentionally uses a separate connection so request telemetry does not commit business work; on PostgreSQL it uses the same direct psycopg adapter.
3. **Uploaded medical records:** metadata is relational; bytes use the selected `record_storage.py` provider. Local filesystem is available. S3-compatible and Vercel Blob adapters exist. Production storage readiness has its own configuration gate; PostgreSQL alone does not make file bytes durable.
4. **Community/message media:** local files are written below the Flask instance directory by `LocalCommunityMediaStorage`; remote storage adapters also exist. This data requires a durable configured storage provider and its own verification.
5. **Operational/local artifacts:** application configuration points the Vercel SQLite fallback and SQLite backups into `/tmp`; local development uses the instance directory. Source bundles also contain static datasets and evaluation data, which are inputs/artifacts rather than the authoritative user database.

No user records were inspected as part of this audit. The SQLite file in a different historical checkout is not evidence for this branch or a Supabase database.

## 2. Migration status and safe procedure

**Status: non-production scaffolding only; not ready for a target migration.** The current baseline is generated from embedded application code and the live target schema has not been read. The two additive migrations are deliberately narrow and are guarded by column/role preflight, but the target may already contain conflicting objects or incompatible types. No migration is approved or applied until the target schema, migration ledger, constraints, indexes, and role inventory are compared read-only.

Before any schema change:

1. Freeze the target identity (project, database, schema) and obtain a read-only schema/migration inventory. Do not infer that it is empty.
2. Create a provider backup and a separate custom-format `pg_dump` archive. Copy the archive off the application instance and retain its checksum/manifest.
3. Restore the archive into a separate scratch database; compare table/index/constraint inventories and core-table row counts before any migration is approved.
4. Author a numbered, forward-only migration plus a reviewed compensating rollback plan. A rollback must preserve rows and must not casually `DROP` or truncate objects. Use expand/backfill/contract for changes that cannot be atomically reversed.
5. Review migration SQL and its `EXPLAIN`/lock impact against a restored copy. Apply only with the explicit operator command and record success/failure without logging credentials.
6. Verify app health and representative data access; retain the pre-migration archive until a separately documented restore drill passes.

Existing backup tools are `scripts/postgres_backup.py`, `scripts/verify_postgres_backup.py`, `scripts/postgres_restore.py`, and `scripts/verify_postgres_backup_restore.py`. The restore drill now requires explicit source/scratch/known-production project refs, nonproduction mode, direct Supabase hosts, scratch-like database names, and an explicit synthetic-only-source acknowledgement before any DB action. It refuses a nonempty scratch public schema before resetting it. `ZENDOC_BACKUP_VERIFY_ALLOW_RESET=true` is required because the scratch schema is reset; the schema is removed on exit by default. The script compares row counts for a fixed core-table list, so it is a smoke drill, not a full checksum/data-equivalence proof. Never point it at production or a data-bearing staging database.

## 3. Vercel configuration (instructions only; no deployment settings changed)

In Vercel Project Settings → Environment Variables, configure the Flask runtime server-side for each intended environment. Copy the PostgreSQL URI from Supabase Dashboard → Connect → **Transaction pooler** for the short-lived Vercel serverless runtime. Keep the URI in `DATABASE_URL` only; do not use a browser/public variable prefix or add it to source control. The adapter requires TLS for Supabase hosts and disables prepared statements for the shared transaction pooler.

Set these values before any production cutover:

| Variable | Required value/state | Notes |
| --- | --- | --- |
| `DATABASE_URL` | Supabase transaction-pooler URI, TLS required | Secret; store only in Vercel server environment variables. Use the dashboard-provided URI and encode reserved password characters as directed by Supabase. |
| `ZENDOC_DATABASE_POOL_MAX_SIZE` | `1` | Per warm Vercel function instance; code bounds this to 8 maximum. |
| `ZENDOC_DATABASE_POOL_TIMEOUT` | `3` | Seconds waiting for a local pool connection. |
| `ZENDOC_DATABASE_CONNECT_TIMEOUT` | `10` | Seconds establishing a PostgreSQL connection. |
| `ZENDOC_DATABASE_REQUIRE_SSL` | `true` | Supabase hosts still force TLS if this is accidentally disabled. |
| `ZENDOC_DATABASE_STATEMENT_TIMEOUT_MS` | `15000` | Transaction-local query timeout. |
| `ZENDOC_DATABASE_LOCK_TIMEOUT_MS` | `5000` | Transaction-local lock wait bound. |
| `ZENDOC_DATABASE_IDLE_TRANSACTION_TIMEOUT_MS` | `10000` | Transaction-local idle bound. |
| `ZENDOC_POSTGRES_RLS_ENFORCED` | `false` until complete policies and identity tests pass | Production PostgreSQL startup is blocked while false. |
| `ZENDOC_REQUIRE_DURABLE_DATABASE` | `true` | Keep enabled in Preview and Production. |
| `ZENDOC_PERSISTENCE_VERIFIED` | `false` until the complete live persistence/restart suite passes | Never set true based only on configuration or a successful `SELECT 1`. |
| `ZENDOC_BACKUP_VERIFIED` | `false` until an off-instance backup and restore drill pass | A valid archive alone is not a restore drill. |

Also configure the existing required production application variables through Vercel’s encrypted environment-variable UI. Do not paste credentials into chat, commit them, include them in client bundles, or expose them through readiness output. Do not change production settings or deploy as part of this audit.

Supabase documents the transaction pooler for serverless functions, its prepared-statement limitation, and the need to keep secret/service credentials server-side: [PostgreSQL connections](https://supabase.com/docs/guides/database/connecting-to-postgres), [RLS](https://supabase.com/docs/guides/database/postgres/row-level-security).

## 4. RLS policy matrix and status

**Current code evidence:** Application-table RLS policies are not installed. V0001 provides transaction-local identity functions and a narrowly scoped API-token resolver for a pre-created `zendoc_runtime` role. V0002 enables and forces owner RLS only on the dedicated synthetic verification table. Signed Flask session IDs are set before the user lookup; verified API-token requests use the resolver before reading token rows when RLS mode is enabled. `postgres_rls_status()` checks RLS, FORCE, policy presence, and runtime `BYPASSRLS`; production PostgreSQL startup is blocked until the flag is enabled and readiness passes. Login-by-email, recovery tokens, device keys, invitations, organization membership, and service workflows still need a complete table/access-path policy map. Supabase `postgres`/service roles may bypass RLS, so merely enabling policies does not prove runtime enforcement.

The following is the required policy design to validate against the real table inventory; it is not an implemented or tested policy set:

| Data class / actor | Allow only when | Default / deny case |
| --- | --- | --- |
| Patient-owned health, profile, metric, record, timeline, appointment and message data | Authenticated patient identity maps to the row owner; explicit scopes/grants govern delegated access | Deny missing identity, inactive account, mismatched owner, revoked/expired grant, or unscoped access |
| Family members/caregivers | Active family grant links the patient and grantee, requested scope matches, and grant is unexpired/unrevoked | Deny absent, revoked, expired, or out-of-scope grant |
| Doctors and other provider roles | Provider identity is active/verified as required, has a matching appointment/relationship or patient grant, and requested purpose/scope is allowed | Deny cross-patient access without an active relationship and scope |
| Hospitals, pharmacies and labs | Organization membership is active and the record/order/referral is explicitly tenant-linked; each action is role and workflow scoped | Deny cross-organization reads/writes, unlinked records, and role mismatch |
| Government/public-health roles | Access is to explicitly approved aggregate/de-identified data or a separately authorized workflow | Deny direct identifiable patient access by default |
| Administrators | Narrow, audited support operations with explicit server-side authorization | No blanket client-side admin access; deny anonymous or unaudited access |
| Shared catalogs, public geography, approved public sources | Explicit read-only grants to the intended server/API roles | Deny writes and private-data reads by default |
| Migration/maintenance | Separate short-lived operator role, used only by explicit migration/backup jobs | Never expose to browser/API clients; runtime role must not inherit bypass-RLS privileges |

Before enablement, map every user-accessible table and relationship to one class, use a least-privilege runtime role that cannot bypass RLS, and test both positive and negative access with distinct patient/provider/organization identities. The existing custom ZENDOC authentication is not automatically equivalent to Supabase `auth.uid()`. The current helper reads transaction-local settings set after Flask authentication; PostgreSQL custom GUCs are mutable by any connection using the runtime credential, so this is request context propagation, **not a trusted database security boundary against arbitrary SQL executed as that role**. Do not enable app-table RLS on the strength of this prototype.

The planned trusted bridge must bind database-visible identity to proof the runtime role cannot forge: either migrate authentication to Supabase Auth/JWT claims verified by Supabase, or sign a short-lived actor/role/expiry/request claim in Flask and validate that signature in a narrowly scoped `SECURITY DEFINER` helper whose verification key is inaccessible to the runtime role. Policies must call the validating helper (not trust raw actor GUCs), and each request must set only validated, transaction-local claims. Key management, pgcrypto availability/permissions, function owner, login/recovery flows, and pool reset behavior require validation on the isolated target before final SQL is authored.

Application policy design scope after inventory: user profile/account and auth-token tables; patient health data and care plans; appointments/messages/consents; family grants and delegated access; provider profiles, schedules, and care relationships; hospital/pharmacy/lab organizations, memberships, locations, inventory/orders/referrals; AI conversation/automation/audit records; and shared public catalogs/aggregate datasets. For each table, record tenant/owner key, joins proving delegated access, read/write scope, service actor, anonymous behavior, and an explicit deny case. Use separate narrow policies for patient-owned, granted family, provider relationship, tenant membership, audited admin, and server maintenance classes. Avoid generic admin bypasses and give no browser role table-owner or `BYPASSRLS` privileges.

## 5. Verification evidence

- **Repository tests:** focused migration/recovery, inventory guard, persistence, connection failure, and backup-target suite: `$env:PYTHONPATH='C:\Users\SAMSUNG USER\Documents\Codex\2026-12-11\zendoc-complete-supabase-postgresql-integration-work\outputs\zendoc-deps'; $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'; python -m pytest -vv -x -s tests/test_supabase_postgres_integration_v1.py tests/test_persistence_attestation_v1.py tests/test_postgres_restore_env_v1.py` — **30 passed, exit 0** (3.00s). Plugin autoload enabled: `python -m pytest -q tests/test_supabase_postgres_integration_v1.py tests/test_persistence_attestation_v1.py tests/test_postgres_restore_env_v1.py` — **30 passed, exit 0** (2.85s). Both suites use stubs, not live PostgreSQL. The earlier apparent hang was not reproduced: the only process observed at output handoff was pytest's Python process; it exited normally after polling, and `Get-Process` found no lingering Python/pytest process. The tests create no live pool, worker, or DB connection; no application resource shutdown defect was identified. CIM inspection was denied by the managed host.
- **Dependency install:** plain `python -m pip install --disable-pip-version-check 'psycopg-pool>=3.3,<4'` downloaded 3.3.4 but failed writing the managed user-site directory (`WinError 5`, exit 1). Install into the task's writable output folder succeeded: `python -m pip install --disable-pip-version-check --upgrade --target 'C:\Users\SAMSUNG USER\Documents\Codex\2026-12-11\zendoc-complete-supabase-postgresql-integration-work\outputs\zendoc-deps' 'psycopg-pool>=3.3,<4'` — **exit 0**, installed `psycopg-pool 3.3.4` and `typing-extensions 4.16.0`. But importing `psycopg_pool` with that target on `PYTHONPATH` fails, **exit 1**, because psycopg's binary DLL is blocked by Windows Application Control and no system libpq is installed. Package installation is solved; local real driver/pool execution remains blocked by this host restriction.
- **Other local checks:** AST parsing of 15 Python files: exit 0; migration CLI `--help`: exit 0; synthetic verifier `--help`: exit 0; `git -c core.whitespace=cr-at-eol diff --check`: exit 0. `python scripts/database_schema_inventory.py` without credentials safely reported `BLOCKED` and exited 1.
- **Live PostgreSQL connectivity and CRUD/rollback:** not run. `DATABASE_URL` is absent from the environment.
- **Restart/redeployment persistence, concurrency, connection failure behavior:** not run.
- **RLS identity separation and unauthorized access:** not run against PostgreSQL; the app-table policies are absent. `scripts/verify_supabase_nonproduction.py` is prepared to exercise synthetic owner/cross-user/anonymous CRUD, rollback, concurrent pooled identities, and a second-process persistence sentinel after V0002 is applied.
- **Migration upgrade/rollback on scratch PostgreSQL:** not run; no live test target was configured. The explicit runner and paired bridge migration are present but not applied.
- **Backup availability and restore:** not run. Existing tools can create and verify archives, but there is no evidence of a live backup or successful restore drill.

## 6. Completion status

| Deliverable | Status | Evidence / blocker |
| --- | --- | --- |
| Database architecture audit | **PARTIAL** | Source audit completed; live target schema and Supabase state remain unknown. |
| Migration files and rollback instructions | **PARTIAL** | Checksummed runner and two narrow additive migrations/rollbacks are prepared; full table migrations await live schema inventory. |
| Secure Vercel configuration instructions | **PARTIAL** | Required variables and secret handling documented; no Vercel project configuration inspected or changed. |
| RLS policy matrix and test results | **PARTIAL** | Transaction-local request-context prototype, synthetic-table RLS policy, policy matrix, and readiness gate exist; a signed/JWT-verified trust boundary, application-table policies, and live identity-isolation tests are still needed. |
| Live persistence/restart evidence | **BLOCKED** | No configured `DATABASE_URL` or live Supabase access. |
| Backup/restore evidence | **BLOCKED** | No configured live database or verified off-instance backup/scratch restore. |
| Exact remaining blockers | **COMPLETE** | See below. |

### Exact remaining blockers

1. No live non-production Supabase URLs are configured; live reads/writes, inventory, migrations, persistence, and restore cannot run. The local host also blocks psycopg's binary wrapper and has no libpq fallback.
2. `psycopg-pool` is approved and declared; package mirror access works and the dependency installed into a temporary target. A normal install needs a writable site-packages directory or managed virtual environment.
3. The additive migration runner and helpers are reviewable scaffolding only. Do not apply them until the actual non-production target inventory, legacy/versioned migration ledgers, role grants, and existing objects are reviewed; no full schema migration has been authored.
4. Current identity GUCs are mutable by the DB credential and are not a trusted boundary against arbitrary SQL; the signed/JWT-verified identity design and all app-table RLS policies remain unimplemented pending target and auth-flow review.
5. No live separate-user CRUD/rollback, concurrency/failure, restart, migration rollback, backup, or restore evidence exists.
6. No Vercel project environment or Supabase production configuration was changed; production deployment remains untouched.
7. The earlier apparent pytest hang has not been reproduced in the focused runs; those test results remain offline only, and actual PostgreSQL integration still requires a host with a usable psycopg/libpq stack.

### Exact manual action for live verification

Create or select a **non-production Supabase project** containing no real patient data. In a secure local/operator environment (not chat and not Vercel), configure:

- `DATABASE_URL`: runtime URI for the transaction pooler using a dedicated role with `NOBYPASSRLS` that does not own application tables.
- `ZENDOC_SCHEMA_INVENTORY_DATABASE_URL`: direct, read-only schema-inventory connection.
- `ZENDOC_MIGRATION_DATABASE_URL`: direct non-production migration connection, only for a separately reviewed apply or rollback.
- `ZENDOC_DATABASE_ENV=nonproduction`, `ZENDOC_EXPECTED_SUPABASE_PROJECT_REF=<nonprod-project-ref>`, `ZENDOC_EXPECTED_DATABASE_NAME=<expected-db-name>`, and `ZENDOC_PRODUCTION_SUPABASE_PROJECT_REF=<known-production-project-ref>`.
- For a reviewed migration only, `ZENDOC_SCHEMA_INVENTORY_APPROVED=true` and `ZENDOC_ALLOW_SCHEMA_MIGRATIONS=true` in that secure operator shell.

Use this sequence, stopping after inventory for review before enabling apply:

1. `python scripts/database_schema_inventory.py` — read-only target inventory.
2. `python scripts/database_migrations.py status` — read-only version/checksum plan.
3. Review target inventory against both migration preflights and the full app schema. Apply only after the target is confirmed isolated and compatible: `python scripts/database_migrations.py apply` with the two explicit migration approval variables set in that same operator shell.
4. Set `DATABASE_URL` to the non-production **transaction pooler** URI and run `python scripts/verify_supabase_nonproduction.py --create`. Record the printed synthetic `run_id`.
5. Restart/redeploy only the non-production Preview using that same non-production DB, then run `python scripts/verify_supabase_nonproduction.py --verify-run-id <run_id>` in a fresh process. On success, remove only that synthetic run with `python scripts/verify_supabase_nonproduction.py --cleanup-run-id <run_id>`.
6. For backup/recovery, use a synthetic-only source DB and a disposable separate scratch Supabase project/database. Set `DATABASE_URL`, `ZENDOC_BACKUP_VERIFY_DATABASE_URL`, `ZENDOC_EXPECTED_SUPABASE_PROJECT_REF`, `ZENDOC_BACKUP_VERIFY_TARGET_PROJECT_REF`, `ZENDOC_PRODUCTION_SUPABASE_PROJECT_REF`, `ZENDOC_DATABASE_ENV=nonproduction`, `ZENDOC_BACKUP_VERIFY_ALLOW_SYNTHETIC_SOURCE=true`, and `ZENDOC_BACKUP_VERIFY_ALLOW_RESET=true`. Both DB names must contain `verify` or `scratch`; both URLs must match their stated direct Supabase refs and differ from the known production ref. Run `python scripts/verify_postgres_backup_restore.py`. Scratch is reset and cleaned up by default. Keep `ZENDOC_BACKUP_VERIFIED=false` unless this and provider backup/PITR checks are independently recorded.

Vercel Preview should receive only the non-production runtime pooler URL, `ZENDOC_REQUIRE_DURABLE_DATABASE=true`, and verification flags false. Do not add inventory or migration credentials to Vercel. Keep `ZENDOC_POSTGRES_RLS_ENFORCED=false` until the complete application table policies and role-specific positive/negative live tests exist; the synthetic table test does not qualify. Share only schema metadata and redacted results, never credentials or patient rows. Full table-specific migrations and RLS policies can then be prepared against observed state. Keep direct inventory/migration credentials out of Vercel; Vercel should receive only the least-privilege runtime pooler URI.
