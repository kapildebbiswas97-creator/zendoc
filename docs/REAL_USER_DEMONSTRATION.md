# Real User Demonstration Record

## Environment

The role checks used a local Flask application and a disposable SQLite database under the operating-system temporary directory. No production database, production deployment, paid API, message delivery, external booking, or payment was used. The test accounts were synthetic. They were fixture-provisioned directly for role-boundary checks; the real registration/Terms acceptance flow was intentionally not submitted because that would accept legal terms on behalf of test users.

One earlier disposable run used database path `C:\Users\SAMSUN~1\AppData\Local\Temp\zendoc-acceptance-7de7062ea2cf441bb502edc4cc70e33b\zendoc.sqlite3`. The server rendered the landing page with HTTP 200, accepted local synthetic logins, and rendered role dashboards with HTTP 200. The prior run used source loaded before the current durable-dispatch code fix; current code behavior is separately covered by the test-client regressions listed below.

## Required roles

| Role | Account evidence | Demonstrated result | Status |
|---|---|---|---|
| Patient A | Synthetic local patient account | Local login/dashboard; Agent OS health-history command; profile update/read; local profile persistence; agent task execution. | PARTIAL |
| Patient B | Separate synthetic local patient account | Cross-patient profile read and write denied with HTTP 403; unauthenticated read returned HTTP 401. | PARTIAL |
| Family member | No isolated family-member demo account was exercised in this run. | No family/dependent workflow or consent delegation demonstrated. | NOT TESTED |
| Doctor | Synthetic local doctor account | Login/dashboard HTTP 200; request to owner-only Corporate page denied HTTP 403. | PARTIAL |
| Hospital administrator | Synthetic local hospital account | Login/dashboard HTTP 200 only. Organization/staff/department workflows not demonstrated. | PARTIAL |
| Clinic staff member | No isolated clinic-staff demo account was exercised. | No staff assignment, queue, or clinic workflow demonstrated. | NOT TESTED |
| Laboratory administrator | No isolated laboratory-admin demo account was exercised. | No catalogue, diagnostic booking, report, or payment workflow demonstrated. | NOT TESTED |
| Pharmacy administrator | Synthetic local pharmacy account | Login/dashboard HTTP 200 only. Inventory, prescription validation, order, and delivery workflows not demonstrated. | PARTIAL |
| Platform administrator | Synthetic local owner/admin account | Local owner page access HTTP 200 and Corporate objective workflow; role-specific platform administration acceptance is incomplete. | PARTIAL |
| Corporate owner | Synthetic local owner account | Created/planned/ran an internal recorded-data-only objective; three shared tasks completed and an internal report row was read back. Doctor access was denied. No external outreach or transaction. | PARTIAL |

## Executed journeys

### Synthetic patient: local assistant and profile isolation

- Patient A submitted “Summarize my recent health history” to the local Agent OS. The bounded HealthMemoryAgent called registered local read tools. A current regression test verifies that the shared task is already in `running` state before care-chain preparation and tools, then verifies a persisted, redacted execution trace pointer after the tool work returns.
- Current isolated evidence capture read back task `1`, evidence `1`, and correlation ID `8be0e013e6854902b31aab855e740fda`; the persisted tool names were `get_health_memory_context` and `search_health_memory_evidence`. `source_verified=false`. See [the redacted evidence artifact](../outputs/acceptance/specialist-execution-evidence.json).
- On a disposable SQLite API run, Patient A updated and read a synthetic profile value with HTTP 200. Patient B's cross-patient read and update returned HTTP 403. A follow-up read by Patient A showed the original synthetic value was unchanged after Patient B's denied update. Unauthenticated access returned HTTP 401.
- This verifies local application authorization and SQLite behavior only. It does not verify PostgreSQL RLS, model-provider execution, clinical correctness, or external record exchange.

### Corporate owner: internal report from recorded data

- The synthetic owner created, planned and ran one internal financial-report objective through local Corporate Office routes; each route returned HTTP 200.
- The objective persisted as `execution_completed`. The local database showed three completed shared tasks for finance snapshot, cashflow analysis and AI CEO report generation, plus one internal report record.
- The report used only recorded founder-entered platform data. It was not verified against bank systems, audited statements, revenue records or external research, and it was not sent to anyone.

## Visual proof limitation

No screenshot or screen recording is attached. The CUA environment reported that local browser access was unavailable; the existing browser windows were minimized and could not be activated through the available session. No screenshot was fabricated or captured from a substitute page. The local HTTP route and test-client evidence is reproducible, but the required visual through-UI demonstrations remain BLOCKED until a controllable local browser session is available.

## Reproduction

```powershell
python -m pytest tests/test_specialist_durable_dispatch_v1.py tests/test_specialist_workflow_persistence_v1.py tests/test_specialist_agent_os_v1.py tests/test_unified_execution_service_v1.py tests/test_shared_execution_journal_v1.py -q
```

Result at the recorded run: 28 passed, exit code 0. The route-level regression was also run separately and reported 14 passed, exit code 0. The new durable-dispatch file separately reported 4 passed, exit 0. These runs overlap; their counts are not additive.

## Remaining multi-role work

Family member, clinic staff and laboratory administrator flows still need isolated synthetic accounts. Each role needs frontend-visible login, consent/permission checks, a complete domain workflow, independent database read-back, failure/recovery exercise and captured screenshot or recording. Current dashboard HTTP 200 responses do not satisfy those workflows.
