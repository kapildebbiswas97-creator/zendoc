# ZENDOC Platform Feature Inventory

Generated for branch `codex/zendoc-unified-platform-20261212` from the current source tree. The [machine-readable inventory](PLATFORM_FEATURE_INVENTORY.json) is the detailed crosswalk for every discovered Flask route, Python backend module, healthcare and Corporate agent, registered tool, declared database table, test file, template, static asset, dependency and integration probe.

## Inventory coverage

The generator is source-only: it parses Python AST and SQL text and does not import the app, call a provider or read secrets. Current counts:

| Surface | Count |
| --- | ---: |
| Flask routes / API handlers | 610 |
| Python backend modules | 290 |
| Registered healthcare agents | 27 |
| Corporate Office agents | 33 |
| Healthcare tools | 57 |
| Corporate tools | 39 |
| SQL table identifiers detected by source scan (heuristic; not an authoritative table count) | 193 |
| Test files | 267 |
| Templates | 113 |
| Static assets | 54 |
| Runtime integration probes | 8 |

The JSON maps each route to its handler and backend file, referenced templates, SQL identifiers in that module, and tests that mention its handler/module. The SQL source scanner is heuristic and can count SQL keywords as table-like identifiers; it must not be used as a true table total. The independently captured [legacy schema inventory](LEGACY_SQLITE_SCHEMA_INVENTORY.json) records 186 SQLite table schemas (183 created at startup and 3 via lazy initializers) and one additional PostgreSQL/pgvector-only schema, with 187 source-declared names. Agent records list declared tools; tool registries list risk, roles, consent/approval flags, and Corporate permissions. Test links are navigational references, not proof of behavioral coverage. SQL and dynamic route extraction can miss dynamically assembled declarations; review generator/source when adding patterns it does not parse.

The individual assessment ledger is [FEATURE_BY_FEATURE_ACCEPTANCE.md](FEATURE_BY_FEATURE_ACCEPTANCE.md). It includes each route declaration, source-declared table, registered tool and integration probe. Unexecuted surfaces stay NOT TESTED or BLOCKED.

## User mission crosswalk

| Mission area | Existing code path and interface | Current state and evidence boundary |
| --- | --- | --- |
| ABDM, ABHA, HPR/HFR, records exchange and consent | `interoperability_gateway.py`, `interoperability_routes.py`, `health_access.py`, `health_profile` and consent/record routes; `InteroperabilityAgent` | Interoperability planning and consent boundaries exist. No verified ABDM production/sandbox exchange is evidenced in this worktree. |
| PM-JAY, Ayushman Bharat and schemes | `benefit_sources.py`, `carefin_cases.py`, CareFin routes and `CareFinAgent` | Source-aware discovery and case workflows exist. Personal eligibility/approval/payment requires an authoritative agency response. |
| Government services and digital identity/documents | Public-source registries/ingestion, identity-verification routes and document extraction | ZENDOC-owned discovery and identity/document workflows exist. No authorized government transaction or identity-provider integration was verified. |
| Hospitals, clinicians, pharmacies, labs and diagnostics | Provider onboarding/service, organizations, pharmacy and diagnostic routes/services | Local registration, discovery and request workflows exist. External availability, stock, credentials and fulfilment require connected providers. |
| Appointments, referrals, emergency, consultations and follow-up | Appointment, referral, telehealth, calls, connected-care and care-journey routes; `CareAgent`, `BookingAgent`, `ReferralAgent`, `DiagnosticsAgent`, `SafetyAgent` | ZENDOC-owned lifecycle and human gates exist. External booking/dispatch is not complete without provider confirmation. |
| Records, family health and longitudinal management | Health records, timeline, family routes, Health Memory and consent/access models | Local persisted workflows and access controls are covered by repository tests. No external health-record exchange was verified. |
| Pharmacy, prescriptions and delivery | Pharmacy catalog, inventory/fulfilment routes, prescription/allergy checks and related agents | Internal safety and fulfilment staging exist. Real stock, authorized purchase and delivery need live pharmacy/logistics evidence. |
| Insurance, LIC, insurers/TPAs, NHCX and claims | Payer/financial, CareFin, payment and partner API code | No verified LIC, insurer/TPA, NHCX or end-to-end claims integration was found. Claims, pre-authorization and appeals remain a major implementation/integration gap. |
| Eligibility, coverage, pre-authorization, billing, claims and grievances | CareFin case workflows, organization benefits, operational fulfilment, payment and grievance/feedback routes | Internal case tracking exists; authoritative coverage, pre-authorization and settlement are not confirmed by local records. |
| Telemedicine, video, messaging and reminders | Telehealth, call signaling, Connect messaging, notifications and reminder modules | Internal workflows exist; real-world reliability depends on configured/verified delivery, TURN and two-device tests. |
| Payments, invoices, refunds and reconciliation | Payment gateway, checkout, invoice/refund and financial routes | Code and tests exist. No live payment, refund or reconciliation was performed or verified. |
| AI CEO, Corporate Office, research and automation | Corporate routes/engine/schema, 33-agent registry, 39 tools, healthcare `agent_registry`, `agent_executor`, shared task/approval services | Local agent/tool/task flows exist. The new task/approval links are tested in local app tests; PostgreSQL persistence for the full Corporate schema and one unified REA dispatcher remain incomplete. |

The repository’s [Feature Truth Matrix](FEATURE_TRUTH_MATRIX.md) and [data collection plan](DATA_COLLECTION_PLAN.md) contain additional capability-specific boundaries and source onboarding gaps. They are design evidence, not live service verification.

## Progress scorecard

The following historic percentages describe whether a broad mission area has any mapped code boundary; they are not implementation, acceptance, or product-completion percentages. See [PRODUCTION_READINESS_REPORT.md](PRODUCTION_READINESS_REPORT.md) for current delivery blockers and individual acceptance totals.

| Measure | Progress | Denominator and interpretation |
| --- | ---: | --- |
| Implementation surface | **100% (12/12)** | Each of the 12 mission areas maps to at least one existing ZENDOC module or workflow boundary. This counts partial/internal paths and does not mean every requested subfeature is implemented. |
| External integration verification | **0% (0/12)** | No mission area had an independently checked live external transaction/response in this work. Unit tests and provider configuration do not count. |
| Security control coverage | **75% (3/4 control families)** | Local code/tests cover identity/role authorization, consent/permission boundaries, and human approval gates. Production-grade PostgreSQL tenant isolation/RLS is the missing fourth family and remains disabled/unverified. This is control-family inventory coverage, not an overall security audit score. |
| Real end-to-end verification | **0% (0/12)** | No live user journey was run through an external source service and independently verified end to end during this task. Local regression tests do not count as a real-world outcome. |

## Important limits and next execution work

- No feature or route was removed to create this inventory. Counts reflect source declarations, not unique user-visible capabilities.
- Keep existing role, consent, clinical, financial and approval gates. Never infer a booking, government entitlement, medical decision, dispatch, delivery, claim, payment or refund from an internal task status.
- The corporate-to-shared task/approval linkage currently relies on the local application schema. PostgreSQL needs reviewed, complete healthcare and Corporate migrations before that path can be called durable there.
- The current Supabase identity-context migration reads mutable custom GUCs; it is not a trusted RLS identity boundary. App-table RLS must not be enabled on that basis.
- Integration probe definitions identify checks the application can perform. This inventory did not run provider probes, because some may contact external systems or incur charges.
- Next critical journey should be a consented patient-to-connected-provider diagnostic/consultation workflow with idempotent task state, explicit human booking approval, authoritative provider confirmation, persisted timeline evidence and recovery tests. Do not broaden into more external integrations until its authorized nonproduction provider path is available.

## Reproduce the inventory

```powershell
python scripts/generate_feature_inventory.py
```

The generated JSON is intentionally comprehensive and may be large. Review `scripts/generate_feature_inventory.py` when adding decorators, dynamic schema patterns or registry construction styles that need to be recognized.
