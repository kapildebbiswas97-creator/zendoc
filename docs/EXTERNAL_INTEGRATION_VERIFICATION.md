# External Integration Verification

No external integrations were independently verified in this acceptance run. The local app's integration probes were not executed. No secrets were read, no paid APIs were called, and no production endpoint or live person was contacted.

| Probe | Verification status | Exact blocker / safe next action |
|---|---|---|
| PostgreSQL/database | BLOCKED | No explicitly disposable PostgreSQL instance was available. Provision a non-production test database with supported extensions; identify host/project/database without exposing its URL in logs; then run migrations and isolation tests. |
| SMTP/email | BLOCKED | No authorized disposable SMTP sink. Configure a local sink such as a developer-owned test mailbox only after explicitly identifying it; verify delivery and duplicate handling without contacting patients. |
| Object storage | BLOCKED | No disposable storage bucket configured. Provision a non-production bucket and verify upload, authorization, retention, restore and deletion before calling Blob/storage complete. |
| Razorpay/payment | BLOCKED | No payment sandbox authorization/credentials. Supply a sandbox account through a secure runtime channel, then verify signatures, duplicate webhooks, refunds and reconciliation without real charges. |
| Official/public data | BLOCKED | No authorized public-service integration tenant or authenticated transaction endpoint was identified. A public-data catalog or form is not an official transaction. Obtain the relevant agency sandbox/onboarding. |
| TURN/telehealth | BLOCKED | No two-device call test and TURN credentials. Configure an isolated call test environment; verify media connection and teardown between separate synthetic users. |
| Places/provider discovery | BLOCKED | The live discovery probe may incur charges and was not authorized. Use a provider sandbox or a free explicitly authorized endpoint; independently verify identity/address and keep availability separate from discovery. |
| AI model runtime | BLOCKED | No model-provider request was made or independently verified. The local deterministic fallback is not model execution evidence. If authorized, configure a no-cost/local or approved sandbox provider and verify provider/model identifiers, refusal and PHI boundaries. |

## Healthcare partner and government connections

ABDM/ABHA, HPR/HFR, PM-JAY and state schemes, health-record exchange, NHCX, LIC, insurers/TPAs, hospital/provider systems, labs, pharmacy stock/fulfilment, emergency dispatch, telemedicine, payment, messaging and government digital-identity transactions remain unverified as external integrations. The source contains ZENDOC-owned interfaces and planning/workflow components, but no authorized external response or independently verified transaction was captured here.

## No fabricated completion

An internal task, local database row, HTTP 200 response, source registry entry, public-source discovery result, or UI handoff does not establish that an external provider accepted a booking, insurer approved a claim, government service completed a transaction, medicine was in stock, delivery occurred, payment settled, call connected, email was delivered, or model provider answered. Each remains blocked until a permitted test environment returns authoritative evidence that can be correlated and read back.
