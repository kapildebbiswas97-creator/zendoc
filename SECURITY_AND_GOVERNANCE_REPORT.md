# Security and Governance Report

## Implemented controls

- Corporate routes use the existing `owner_required` server-side guard; engine mutations call owner assertion.
- Mutating web operations use the application's CSRF mechanism.
- Agent tool calls are resolved through registered tools and permission checks; unknown tools/agents end in a `dead_letter` state and audit record.
- Tool inventory is bounded to recorded data and internal drafts plus consequential-action request tools. It does not send messages, move money, deploy code, or make clinical decisions.
- Consequential requests create a persisted human approval request. Approval records a human decision; execution remains manual.
- Task attempts are bounded and retried with backoff. Objective planning reports departments omitted by the configured task budget.
- Registry seeding marks noncanonical old agent rows retired rather than deleting records.

## Evidence and limitations

The focused corporate suite passes 21 tests covering registry shape, delegation, retries, dead-letter behavior and offline DDL translation. The full Python suite currently has 38 failures with PostgreSQL modules excluded; collection of three additional PostgreSQL modules is blocked by psycopg/libpq load restrictions. There is no live PostgreSQL, deployed route, penetration test, external callback, backup/restore or two-account acceptance evidence.

The corporate audit chain/integrity interface is application-level evidence; this assessment does not claim immutable external storage or tamper-proof audit records. Secrets, service integrations and production authorization configuration require deployment-specific review. Treat the system as a bounded internal draft/task workflow until those checks pass.

## Governance gates

Keep durable database required and persistence unverified. Human owner approval remains necessary for external publication/communication, financial commitments, production changes, permission changes, clinical decisions, and sensitive hiring/employee actions. Do not grant an agent broader tools as a shortcut around a blocked integration.
