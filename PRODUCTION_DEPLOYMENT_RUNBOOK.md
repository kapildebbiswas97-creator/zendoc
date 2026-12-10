# Production Deployment Runbook (Acceptance Still Required)

This is a gated runbook; the current branch has not been deployed. Do not open the persistence gate until every persistence acceptance step succeeds.

## Before deployment

1. Review the branch diff and resolve all 38 currently reported non-PostgreSQL suite failures; rerun complete Python collection and tests in a writable, policy-compliant environment.
2. Install dependencies from `requirements.txt` in the same runtime/container as deployment. Run the deployment startup command and health check. There is no frontend build script in `package.json`.
3. Configure secret values only in the deployment secret manager. Never commit or paste them into logs/chat.
4. Keep `ZENDOC_REQUIRE_DURABLE_DATABASE=true` and `ZENDOC_PERSISTENCE_VERIFIED=false`.

## Database acceptance

1. Confirm a restorable backup and use a disposable PostgreSQL database first.
2. Configure `DATABASE_URL` and a runtime in which psycopg/libpq loads.
3. Apply the additive corporate schema; inspect tables, constraints, indexes and migration behavior.
4. Test owner authorization, task/approval/audit writes, transaction rollback, and forbidden user access.
5. Restart the application and database service; verify recorded tasks, approvals and audit chain survive.
6. Back up and restore to a disposable target; verify representative records and application reads.
7. Only after documented evidence passes may the owner change `ZENDOC_PERSISTENCE_VERIFIED` to `true`.

## External acceptance and release

Configure and test search, two-user video, payment sandbox/webhook, SMTP, AI provider, S3 and eKYC separately. Verify actual provider-side result or delivery, not only UI rendering or HTTP acceptance. Run two-user healthcare and owner-only corporate journeys. Capture deployed commit, health checks, logs, external workflow results and rollback target. Deployment, release and rollback actions require the normal human owner approval; this branch itself was not pushed or deployed.
