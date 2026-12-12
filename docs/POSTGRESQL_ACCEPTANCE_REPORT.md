# PostgreSQL Acceptance Report

**Branch under final review:** `codex/zendoc-unified-platform-20261212`  
**Production database access:** none  
**RLS state:** disabled; no production security/persistence flag enabled

## Static implementation evidence

- Ordered reversible migration pairs V0000–V0006 are present under `zendoc/migrations/`.
- The reviewed inventory captures 186 SQLite tables (183 startup-created and 3 lazy) plus one PostgreSQL-only medical-embedding table, with FK and index evidence. See [the schema foundation](POSTGRESQL_SCHEMA_FOUNDATION.md) and [schema inventory](LEGACY_SQLITE_SCHEMA_INVENTORY.json).
- The migration runner verifies order/checksums and refuses unsafe baseline/rollback cases. No migration is applied at application startup.
- Role bootstrap, a separate migrator/runtime design, server-signed actor assertion code, and candidate tenant-policy map are present.
- V0004/V0005 implement the trusted-actor and shared execution-journal schema. Runtime table grants and application-table RLS policies remain off pending database-backed evidence.

## Database-backed acceptance gates

| Gate | Result | Evidence required to pass |
|---|---|---|
| Fresh V0000–V0006 install | BLOCKED | Apply to a positively identified disposable PostgreSQL database and inspect catalog |
| Legacy SQLite upgrade/data semantics | BLOCKED | Seed representative legacy data, migrate/import under a reviewed mapping, compare values and constraints |
| Ordering, checksum and idempotent rerun | BLOCKED | Execute migrations twice and verify ledger/catalog on PostgreSQL |
| Rollback and restore | BLOCKED | Run each down migration on disposable state and restore a pre-migration backup |
| Runtime, migrator and owner role separation | BLOCKED | Query role flags, grants, ownership and denied escalation as each role |
| Signed actor, nonce, PID and transaction binding | BLOCKED | Test valid, forged, expired, replayed, revoked and pooled-connection assertions |
| Same-tenant allow and cross-tenant CRUD denial under RLS | BLOCKED | Database-backed read/insert/update/delete tests, including unauthenticated and GUC-forgery attempts |
| Restart, concurrency and execution-journal durability | BLOCKED | Commit concurrent tasks, restart the application/database, and read correlated events/evidence back |

**PostgreSQL acceptance:** 0 of 8 gates passed on an actual PostgreSQL database (0%). Static or fake-connection unit tests are not counted as database-backed acceptance.

## Verification blocker and safe next operation

No explicitly disposable PostgreSQL database was available or used. Therefore fresh install, upgrade, rollback, restart persistence, real role boundaries, actor assertion verification, and RLS isolation are blocked. No database URL or secret is recorded here.

The next database test must identify the disposable project/instance and database first, verify it is non-production, snapshot it, run the read-only schema/role inspection, then apply migrations as the designated non-superuser migrator. Keep RLS disabled until every gate above passes. Follow [the foundation’s recovery and rollback procedure](POSTGRESQL_SCHEMA_FOUNDATION.md).
