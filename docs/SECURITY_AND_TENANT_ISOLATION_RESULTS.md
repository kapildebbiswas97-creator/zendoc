# Security and Tenant Isolation Results

**Branch:** `codex/zendoc-unified-platform-20261212`  
**Scope:** Local synthetic checks only. No production database, patient account, external service, or deployment was used.

## Observed local authorization cases

The prior isolated SQLite run used fixture-created synthetic accounts. These results cover only the routes and records in that run.

| Scenario | Observed result | Scope |
|---|---|---|
| Patient A reads and updates own profile | HTTP 200; value read back | Local Flask + disposable SQLite |
| Patient B reads Patient A profile by ID | HTTP 403 | One cross-patient read case |
| Patient B updates Patient A profile by ID | HTTP 403 | One cross-patient write case |
| Patient A reads profile after denied update | Original synthetic value remained | Local SQLite read-back |
| Unauthenticated profile read | HTTP 401 | One unauthenticated route case |
| Doctor requests owner-only Corporate page | HTTP 403 | One role-route case |
| Synthetic owner requests Corporate page | HTTP 200 | Route access only; not full admin acceptance |

The profile checks are useful local evidence. They do not establish application-wide authorization, tenant isolation, or database-enforced security.

## Required security gates not verified

| Gate | Status | Evidence needed |
|---|---|---|
| PostgreSQL runtime/migration/admin role separation | BLOCKED | Disposable PostgreSQL role and grant checks |
| Trusted actor assertion and transaction binding | NOT TESTED against PostgreSQL | Valid, forged, expired, replayed, revoked, and pooled-connection tests |
| Tenant RLS CRUD isolation | BLOCKED | Same-tenant allow and cross-tenant read/insert/update/delete denial on PostgreSQL |
| Mutable session/GUC impersonation denial | NOT TESTED against PostgreSQL | Attempted GUC forgery and signed-actor checks |
| Revocation and role-escalation boundaries | NOT TESTED | Database-backed runtime-role negative tests |
| Consent and sensitive disclosure | NOT TESTED end to end | Patient grant/revoke and downstream disclosure read-back |
| CSRF, session hardening, uploads, webhook signatures, rate limits | NOT TESTED as a complete security suite | Security test matrix with exact runs |
| Audit retention and restore integrity | NOT TESTED | Durable audit and restore verification |
| Clinical, payment, booking, and legal approval gates | PARTIAL | Unit and route behavior exists; full external workflow acceptance is missing |

**Security acceptance:** 0 of 9 production-security gates have complete end-to-end evidence (0%). The seven local authorization cases above are narrow positives/denials and do not satisfy those gates.

RLS remains disabled. No production persistence/security flag was enabled. PostgreSQL migrations are implementation artifacts only; no PostgreSQL server was identified or used in this run.

## Reproduction and related evidence

The durable-dispatch regression command is recorded in [END_TO_END_TEST_RESULTS.md](END_TO_END_TEST_RESULTS.md). The synthetic task trace is in [the local execution evidence](../outputs/acceptance/specialist-execution-evidence.json); it contains bounded tool names and event metadata, has `source_verified=false`, and is not external-source evidence.

The role walkthrough and its limits are in [REAL_USER_DEMONSTRATION.md](REAL_USER_DEMONSTRATION.md). Database design and the exact PostgreSQL gate are in [POSTGRESQL_SCHEMA_FOUNDATION.md](POSTGRESQL_SCHEMA_FOUNDATION.md).
