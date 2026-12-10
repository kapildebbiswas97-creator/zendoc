# Corporate Architecture

## Organization

Nine departments are defined in `zendoc/corporate/organization.py`: AI Executive Office, Marketing, Revenue, Operations, Finance, Technology, Security, Product, and People. Runtime invariant checks enforce 33 total agents: AI CEO, eight department executives, and 24 specialists. The executives are AI_CMO, AI_CRO, AI_COO, AI_CFO, AI_CTO, AI_CISO, AI_CPO, and AI_CHRO.

## Runtime flow

The owner creates an objective through `/corporate`. The planner persists CEO-owned work and department tasks, assigning each department task to its executive and generating specialist children with dependencies. Tasks record the delegating agent and path. Bounded internal tools read recorded data or create drafts. Execution writes task and audit state through the corporate schema. Unsupported agents/tools stop in `dead_letter`; retries are bounded and use backoff.

Consequential requests (external communications, financial commitments, production changes and sensitive clinical/permission actions) create human approval requests. Approval records a decision and does not execute an external action. No task response is evidence of publication, payment, deployment, or other external outcome.

## Persistence and boundaries

The package uses the application database adapter and additive table/column setup. PostgreSQL DDL translation has offline unit coverage, but live PostgreSQL schema, transaction, restart, backup and restore behavior have not been verified. Release gates remain durable database required and persistence unverified.

The architecture is an in-process, deterministic corporate work and draft system. n8n is optional and deliberately not connected in this branch. External APIs and consequential actions require separate integrations and human execution/approval. The command center is an owner-only interface, not evidence of production deployment or live service connectivity.
