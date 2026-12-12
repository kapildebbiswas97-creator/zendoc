# Acceptance Run Addendum — 2026-12-12

This addendum records the current implementation and evidence IDs. It supplements reports already present in the shared worktree and preserves their prior content.

## Exact code and test states

| Run | Branch and source state | Command | Result |
|---|---|---|---|
| Full regression, earlier dispatch snapshot | Branch `codex/zendoc-unified-platform-20261212`, HEAD `8c317d5648e78f8f803e23a69eb849694485c3a1`, plus the uncommitted initial durable-task-before-tools patch and its first 3 regression tests. It predates moving care-chain preparation under the task and the final retry/correlation assertions. | `python -m pytest -q` | **1,618 passed in 1,923.79s; exit 0**. Full output is [full-suite-20261212.log](../outputs/acceptance/full-suite-20261212.log). This is not full-suite evidence for the final current source. |
| Final focused execution regression | Same branch and HEAD, current uncommitted source including task-before-care-chain/tool execution and bounded degraded trace evidence. | `python -m pytest tests/test_specialist_durable_dispatch_v1.py tests/test_specialist_workflow_persistence_v1.py tests/test_specialist_agent_os_v1.py tests/test_unified_execution_service_v1.py tests/test_shared_execution_journal_v1.py -q` | **28 passed in 16.76s; exit 0**. |
| Route/persistence regression | Same current source. | `python -m pytest tests/test_specialist_agent_os_browser_persistence_v1.py tests/test_specialist_agent_os_v1.py tests/test_specialist_workflow_persistence_v1.py -q` | **14 passed in 19.99s; exit 0**. Overlaps the focused execution regression; do not add counts. |
| Final committed execution regression | Branch `codex/zendoc-unified-platform-20261212`, exact HEAD `a2bc1100b3faaf60dfceebdd737f1c181afc466d`. | `python -m pytest tests/test_specialist_durable_dispatch_v1.py tests/test_specialist_workflow_persistence_v1.py tests/test_specialist_agent_os_v1.py tests/test_unified_execution_service_v1.py tests/test_shared_execution_journal_v1.py -q` | **28 passed in 25.72s; exit 0**. |
| Final committed route/persistence regression | Same exact HEAD `a2bc1100b3faaf60dfceebdd737f1c181afc466d`. | `python -m pytest tests/test_specialist_agent_os_browser_persistence_v1.py tests/test_specialist_agent_os_v1.py tests/test_specialist_workflow_persistence_v1.py -q` | **14 passed in 11.55s; exit 0**. Overlaps the execution regression; do not add counts. |
| Isolated new dispatch tests | Same current source. | `python -m pytest tests/test_specialist_durable_dispatch_v1.py -q` | **4 passed in 2.91s; exit 0**. |
| Redacted evidence capture | Same current source and disposable test configuration. | `python scripts/capture_local_specialist_evidence.py` | Exit 0; exact evidence below. |

The historical 1,615-pass run at commit `164dd0f4053da1f13f21bcdd2a461a8b4b55281e` is a different source revision and a separate run. None of these counts are combined.

## Independently read-back task evidence

The capture script used a temporary SQLite database and a synthetic patient, disabled local/cloud model execution, performed no external calls, read the resulting task/evidence/events back from SQLite, then deleted the temporary database.

- Shared task ID: `1`, status `completed`.
- Agent: `HealthMemoryAgent`; intent: `health_records`.
- Execution correlation ID: `8be0e013e6854902b31aab855e740fda`.
- Tool calls: `get_health_memory_context`, `search_health_memory_evidence` (both completed).
- Evidence row ID: `1`, type `tool_execution_trace`, digest `834d5fcc696de179eade02b31e4471d4193c8d8fc69734edbaf3968a0ebe51ed`.
- Correlated persisted platform events: `agent.plan.started`, `agent.tool.completed`, `agent.plan.completed`.
- Source verification flag: `false`; the pointer is auditable metadata, not external-source verification.
- Machine-readable artifact: [specialist-execution-evidence.json](../outputs/acceptance/specialist-execution-evidence.json).

The artifact contains only synthetic IDs, allowed tool names/status/timings, a correlation ID and digest. It contains no patient payload, password, token or provider credential.

## Implementation change

Healthcare web and API Agent OS routes now create the shared execution task before care-chain preparation, bounded local advisory, or specialist tools. The tool trace is reduced to sequence/name/status/attempt count/duration/failure category. The evidence journal stores the redacted trace digest and correlation pointer with `source_verified=false`. Transient read-only failures retry once, record `agent.tool.retry`/`agent.plan.degraded`, and leave the shared task `waiting_human`; an injected dispatcher timeout leaves a durable `failed` task. Appointment discovery remains `waiting_human` with no appointment row before explicit patient confirmation.

Changed implementation files:

- `zendoc/agent_task_engine.py`
- `zendoc/specialist_agent_routes.py`
- `zendoc/specialist_orchestrator.py`
- `zendoc/specialist_workflow_store.py`
- Added `tests/test_specialist_durable_dispatch_v1.py`

Also added source-derived acceptance ledgers and evidence scripts. No existing route, registered agent, tool, table, template or original branch was intentionally removed.

## Other acceptance reports found in the shared worktree

While this run was in progress, additional untracked documents appeared: `FULL_PLATFORM_ACCEPTANCE_MATRIX.md`, `AI_AGENT_WORKFORCE_AUDIT.md`, and `CORPORATE_AI_OFFICE_ACCEPTANCE.md`. Their matrix contains blank evidence cells, and the workforce reports identify different Corporate cashflow agents as PARTIAL (`CFO_Budget_Analyst` versus `CFO_Cashflow_Analyst`). The local execution artifact here verifies HealthMemoryAgent only. The prior local Corporate run is described in [REAL_USER_DEMONSTRATION.md](REAL_USER_DEMONSTRATION.md), but its original command output is not retained as a redacted machine-readable trace. These overlapping reports are preserved, but their uncorrelated agent claims are not counted as PASS.

## Remaining acceptance blockers

- The complete full suite was not rerun after the care-chain ordering and final evidence-test refinements. Current focused suites pass; the earlier full suite must not be represented as final-source full-suite verification.
- 57 registered agents are NOT TESTED in the detailed ledger; no agent has full PASS.
- The feature ledger contains 901 inventory records (610 route declarations, 187 source-declared schema objects, 96 tools and 8 integration probes): 23 PARTIAL, 8 BLOCKED, 870 NOT TESTED, 0 PASS, 0 FAIL. A route declaration is not a unique business feature; this is an acceptance surface inventory, not 901 completed product journeys.
- Screenshots/video, browser-visible journeys, restart recovery, PostgreSQL migration/RLS tests, partner sandboxes and external provider verification remain unavailable or untested.
- No production connection, migration, flag change, spend or deployment occurred.

See [PRODUCTION_READINESS_REPORT.md](PRODUCTION_READINESS_REPORT.md) for release blockers and [PLATFORM_READINESS_REPORT.md](PLATFORM_READINESS_REPORT.md) for the earlier PostgreSQL milestone record.
