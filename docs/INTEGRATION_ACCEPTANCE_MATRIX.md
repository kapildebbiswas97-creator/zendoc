# Integration Acceptance Matrix

**Integration verification:** 0 of 8 external service classes independently verified (0%). Source code, local test doubles, HTTP 200 responses, registries, and generated drafts do not count as a verified provider transaction.

| External service class | Status | Local implementation evidence | Required for acceptance |
|---|---|---|---|
| PostgreSQL / Supabase persistence and RLS | BLOCKED | V0000–V0006 migration artifacts and unit tests exist; no PostgreSQL target was used | Disposable PostgreSQL project, schema/role review, migration run, RLS CRUD isolation, restart persistence |
| SMTP/email notifications | BLOCKED | Local notification pathways exist; no delivery was attempted | Authorized disposable SMTP sink, delivery/read-back and duplicate handling |
| Object storage / Vercel Blob | PARTIAL | Vercel Blob signer tests: 8 passed; no live bucket upload, read-back, deletion, or restore | Disposable bucket and authorized upload/download/delete/restore exercise |
| Payment gateway | BLOCKED | Billing/payment routes exist; no payment provider call or charge | Provider sandbox, signature/webhook replay, refund and reconciliation tests |
| Provider/place discovery | BLOCKED | Discovery UI/code exists; no independently verified live provider response; cost-risk call not authorized | No-cost sandbox or explicit spend authorization, then identity/location verification |
| TURN/telehealth transport | BLOCKED | Telehealth/call routes exist; no two-device call was completed | Isolated TURN and two synthetic devices with connected-media and teardown evidence |
| AI model provider | BLOCKED | Model routing code and local deterministic path exist; no model-provider request was made | Authorized no-cost/local or sandbox provider, model ID, refusal and PHI-boundary tests |
| Government, ABDM/ABHA, insurer/TPA/NHCX and scheme services | BLOCKED | Integration points and planning surfaces exist; no authorized service tenant or authoritative response | Service onboarding, test tenant, consent/authorization, source response and transaction read-back |

Healthcare RAG/document ingestion is separately **NOT TESTED**: no authorized corpus, embedding provider, or retrieval store was exercised in this run. No external booking, claim, payment, purchase, communication, or telehealth result is asserted as complete.

No paid service, production credential, production patient data, or production endpoint was used. Keep external actions behind explicit user permission and domain-specific human approval until the service’s sandbox and authorization boundaries have been verified.
