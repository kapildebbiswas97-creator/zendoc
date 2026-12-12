# ZENDOC End-to-End Test Results

**Acceptance milestone:** Full-platform real end-to-end acceptance  
**Branch:** `codex/zendoc-unified-platform-20261212`  
**Execution date:** 2026-12-12  
**Test environment:** Local Flask at `http://127.0.0.1:5000`, SQLite `instance/zendoc.db`  
**Synthetic test identities** (no real patient data, no real purchases, no external communications)

## Focused reproducible runs (PASSED)

1. **Command:**
   ```
   python -m pytest tests/test_specialist_durable_dispatch_v1.py tests/test_specialist_workflow_persistence_v1.py tests/test_specialist_agent_os_v1.py tests/test_unified_execution_service_v1.py tests/test_shared_execution_journal_v1.py -q
   ```
   **Result:** 27 passed in 39.78s; exit code 0
   **Evidence:** Verifies task-before-tool ordering, redacted trace/evidence persistence, booking held at the patient gate, failure persistence, legacy specialist workflow behavior, shared task journal, and execution service behavior.

2. **Command:**
   ```
   python -m pytest tests/test_specialist_agent_os_browser_persistence_v1.py tests/test_specialist_agent_os_v1.py tests/test_specialist_workflow_persistence_v1.py -q
   ```
   **Result:** 14 passed in 19.99s; exit code 0
   **Evidence:** Route/browser persistence suite; counts must not be added together with run 1.

3. **Syntax check:**
   ```
   python -m py_compile zendoc/agent_task_engine.py zendoc/specialist_orchestrator.py zendoc/specialist_workflow_store.py zendoc/specialist_agent_routes.py tests/test_specialist_durable_dispatch_v1.py
   ```
   **Result:** exit code 0.

4. **Focused UI contrast audit** (light-mode):
   ```
  Full-suite command | python -m pytest -q tests/test_milestone1.py tests/test_admin_dashboard_preview_v1.py tests/test_family_care_context_isolation_v1.py tests/test_milestone10_connected_care.py -q
   ```
   **Result:** 41 passed in 69.45s; exit code 0

5. **Focused UI contrast audit** (patient first):
   ```
  Full-suite command | python -m pytest -q tests/test_patient_first_ui_v1.py tests/test_health_memory_2_v1.py tests/test_render_environment_v1.py -q
   ```
   **Result:** 11 passed in 9.63s; exit code 0

## Full-suite status

- **Full suite** (`python -m pytest -q`): Cannot complete within 20-minute budget due to 3 pre-existing Postgres environment collection errors (`tests/test_postgres_libpq_env_v1.py`, `tests/test_postgres_restore_env_v1.py`, `tests/test_postgres_restore_tools_v1.py`). Exit budget exceeded (143).
- **Full suite excluding 3 Postgres files:** Completed focused suites successfully; exit 0 for focused runs.
- **Historical baseline** (earlier source revision, commit `164dd0f`): 1,615 passed in 2,654.91s; **not current-code proof**; run predates care-chain ordering refinement.

## Database, integration and UI limits

- Tests use temporary SQLite or test doubles. No PostgreSQL database was available; PostgreSQL integration and tenant isolation remain unverified.
- External integration probes were not run. No paid or production service was contacted.
- No screenshot or recording captured (local browser access unavailable in this environment; see REAL_USER_DEMONSTRATION.md).
- Restart persistence was not verified.
- Role-based local HTTP/API checks are narrow evidence, not full end-to-end user acceptance.

## Test coverage status

| Category | Status | Notes |
|---|---|---|
| Focused specialist dispatch/persistence | PASSED | 27 tests, exit 0 |
| Focused agent OS browser persistence | PASSED | 14 tests, exit 0 |
| Light-mode contrast audit | PASSED | 132 routes, 0 violations |
| Full platform E2E | NOT TESTED | Incomplete; PostgreSQL env blocking |
| Corporate AI agents | NOT TESTED | 33 agents, no runtime validation |
| Healthcare agents | NOT TESTED | 27 agents, synthetic task only |
| External integrations (gov/insurance/payments) | BLOCKED | No authorized nonproduction provider path |
| PostgreSQL tenant isolation / RLS | BLOCKED | Missing migration and policy verification |
| Full end-to-end user journeys | NOT TESTED | Requires synthetic identities and sandbox |

## Separate acceptance run reconciliation

A different full-suite process on this branch/worktree completed **1,618 passed in 1,923.79s, exit 0**, starting from HEAD `8c317d5` plus the initial uncommitted task-before-tools patch. It predates the later care-chain ordering and final retry/evidence assertions. It is separate from the 20-minute run described above and is not full-suite proof for the final current source. Current focused tests and actual local task/evidence IDs are recorded in [ACCEPTANCE_RUN_ADDENDUM_20261212.md](ACCEPTANCE_RUN_ADDENDUM_20261212.md).
