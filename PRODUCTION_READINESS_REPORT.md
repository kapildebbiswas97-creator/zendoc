# Production Readiness Report

**Overall status: BLOCKED.** Corporate code is integrated on an isolated branch, but the complete Python suite has failures and production infrastructure/integrations have not been accepted. Release gates: `ZENDOC_REQUIRE_DURABLE_DATABASE=true`; `ZENDOC_PERSISTENCE_VERIFIED=false`.

| Area | Status | Remaining evidence/action |
|---|---|---|
| PostgreSQL integration and migrations | BLOCKED | Configure `DATABASE_URL`, psycopg/libpq-capable runtime; apply/validate migrations and constraints against disposable DB, then test transactions/auth. |
| Production dependency install/build | UNTESTED | Install `requirements.txt` and run deployment-equivalent startup/build. `package.json` has no build script; Docker CLI unavailable in previous environment. |
| Provider search | BLOCKED | Configure Google Places (`ZENDOC_PLACES_PROVIDER`, `ZENDOC_GOOGLE_PLACES_API_KEY`) or Healthsites (`ZENDOC_HEALTHSITES_API_KEY`); exercise genuine search, detail and location. |
| Two-user video | BLOCKED | Configure ICE/TURN (`ZENDOC_WEBRTC_ICE_SERVERS_JSON` or TURN host/secret); test media between two authenticated users. |
| Payments | BLOCKED | Configure Razorpay sandbox credentials/webhook; complete payment and verify server-side status. |
| SMTP | BLOCKED | Configure `ZENDOC_SMTP_HOST`, port, username, password and from address; prove delivery/receipt. |
| AI provider | BLOCKED | Configure provider/API key and test real response, timeout, failure and fallback. |
| S3 persistence | BLOCKED | Configure endpoint, region, bucket and credentials; prove upload/retrieval. |
| eKYC | BLOCKED | Configure an actual provider and signed callback; manual evidence review is not eKYC. |
| Restart persistence | BLOCKED | Prove records survive application and service restart on durable PostgreSQL. |
| Backup and restore | BLOCKED | Produce a backup and restore it to a disposable target; verify records and documented recovery. |
| Real-user acceptance | UNTESTED | Exercise separate user/owner accounts for existing healthcare journeys and corporate owner flows. |
| Corporate internal suite | VERIFIED (focused) | 21 focused tests passed in integration checkout. Does not establish deployment behavior. |
| Full Python suite | FAILED / PARTIALLY BLOCKED | 1,466 passed, 38 failed with three PostgreSQL modules excluded; full collection has 3 psycopg/libpq load errors. See `TEST_RESULTS.md`. |

Keep persistence verification false until PostgreSQL migrations, authorization, restart survival, backup and restore pass. No production deployment or live service acceptance is claimed.

## Online AI branch delta (2026-12-11)

This branch adds opt-in Vercel AI SDK chat and structured-output endpoints. They are not active in the connected Vercel preview because no Google key or free-tier-only confirmation is configured. Vercel's initial preview build was ready, but Flask startup failed on a read-only upload path; a code fix now routes temporary files to `/tmp/zendoc`, and that fix is awaiting redeployment. This branch's SSO-protected preview environment is explicitly development-only with `ZENDOC_REQUIRE_DURABLE_DATABASE=true` and `ZENDOC_PERSISTENCE_VERIFIED=false`; it has no `DATABASE_URL`. No live model, PostgreSQL, or restart/restore behavior was verified. Production environment values were not changed.
