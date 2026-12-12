# PostgreSQL Schema Foundation — Inventory and Migration Gate

## Scope captured

`python scripts/capture_legacy_sqlite_schema.py` launches the existing Flask startup initializers against a temporary SQLite file and records the resulting DDL. It does not read PostgreSQL environment variables or connect to a network. The resulting [schema inventory](LEGACY_SQLITE_SCHEMA_INVENTORY.json) records:

- 180 tables created by `create_app(TESTING=True)` startup;
- 255 explicit indexes and zero triggers;
- 184 statically named application-table declarations in `zendoc` source;
- four additional lazy schema tables that are not created during app startup: `direct_upload_intents`, `integration_probe_runs`, `medical_knowledge_embeddings`, and `public_data_refresh_state`;
- per-table SQLite DDL, definition files, candidate initializer functions, and foreign-key edges.

The startup path has 25 schema initializer functions, including monolithic `init_db()` plus 24 module initializers. Normal production PostgreSQL startup deliberately skips this entire legacy DDL path. No attempt was made to convert the SQLite snapshot automatically into PostgreSQL SQL: 159 tables use SQLite autoincrement keys, at least one table has a SQLite datetime expression, and PostgreSQL ID generation, types, `lastrowid`, FK order, booleans, timestamps, JSON text and upsert semantics need reviewed mappings.

## Migration inventory and order

The existing migration directory has V0001 identity helpers, V0002 a synthetic nonproduction RLS fixture, and V0003 diagnostic-link/direct-upload support. V0001 currently uses caller-settable `zendoc.user_id` and `zendoc.role` GUCs for identity; those helpers are not a trusted RLS authorization boundary. V0002 is only a synthetic fixture. V0003 depends on `public.diagnostic_bookings` already existing and is not a substitute for the full healthcare schema migration.

Required migration sequence before any app-table RLS is considered:

1. Operator roles and schema ownership: separate no-login migration, identity-owner and runtime roles; `zendoc_runtime` must not own tables, be superuser, or have `BYPASSRLS`.
2. Existing core/auth and healthcare tables, in dependency order, preserving every source column, nullability, default, check, unique constraint, FK action and index. Use catalog inventory and the SQLite snapshot as sources of truth; do not overwrite existing PostgreSQL objects.
3. Consent, audit, workflow, storage, call/telehealth and Corporate Office tables, including the four lazy tables and all later on-demand schema definitions.
4. Migration for a trusted actor context. Replace the GUC-reading helpers with a signed, nonce-protected, transaction-bound actor context whose backing tables are inaccessible to the runtime role. Pin `SECURITY DEFINER` search paths and grant only function execution.
5. Table-by-table tenant and role policy map, positive and negative cross-tenant tests, `ENABLE ROW LEVEL SECURITY` plus `FORCE ROW LEVEL SECURITY`, grants and ownership verification. Do not enable policies for a table until every access path, service account and background job is accounted for.

Each migration must be checksummed, reversible only where rollback cannot discard data, explicit about prerequisites, and never run on app startup. Before applying to a database, collect the existing PostgreSQL catalog inventory and migration ledger from the explicitly named disposable project. The live catalog is required to avoid colliding with manually created or previously migrated objects.

## Trusted identity design under review

The chosen direction is a server-signed actor assertion, not an actor id or role copied into a mutable GUC. Flask verifies the user's signed session or bearer token against active database identity; the server signs `{user_id, role, expiry, nonce, key_id}` with a dedicated high-entropy HMAC key. A tightly scoped `SECURITY DEFINER` function verifies that signature, expiry, nonce uniqueness and the current role/active state, then records identity keyed to both backend PID and current transaction ID in a private schema. RLS helper functions read only that protected context. The runtime role cannot read or write keys, nonces or context rows and cannot own protected tables. The signing key is provisioned out-of-band into the database and application secret store; it is never committed or printed.

This is a design decision, not a verified boundary yet. It needs review for key rotation, transaction poolers, connection retries, role-change/session invalidation, background workers and transaction boundaries. RLS remains off until this is implemented and positive/negative database tests pass.

## Local tool availability and test boundary

No `psql`, `pg_ctl`, Docker or explicitly identified disposable PostgreSQL/Supabase target was available in this environment. Therefore PostgreSQL migration execution, role grants, transaction-bound identity verification and tenant-isolation tests cannot be honestly reported as passed. The schema capture itself ran only against a temporary local SQLite database. No production database was contacted.
