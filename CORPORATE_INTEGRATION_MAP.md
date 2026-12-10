# Corporate Integration Map

| Component | Source path | Integration/use | Evidence boundary |
|---|---|---|---|
| Department/agent registry | `zendoc/corporate/organization.py` | Single canonical 9-department, 33-agent registry | Static invariant and tests; deployed database unverified |
| Task planner/executor | `zendoc/corporate/engine.py` | Objective planning, delegation graph, dependencies, retries, dead letters, reports | Focused tests pass; external actions intentionally not executed |
| Tool catalog | `zendoc/corporate/tools.py` | Read-only recorded snapshots, internal drafts, explicit approval-request tools | No provider API integration claimed |
| Persistence | `zendoc/corporate/schema.py`, `state.py` | Additive corporate task, approval, audit, permission and registry state via app DB adapter | Offline PostgreSQL DDL translation tested; live DB untested |
| HTTP interface | `zendoc/corporate/routes.py` | Owner-protected `/corporate` page, overview, objectives, tasks, approvals, controls, permissions, knowledge, reports | Registered in app factory; automated focused tests only |
| Startup | `zendoc/__init__.py` | Registers blueprint and additive schema initialization | App tests; production startup not exercised |
| Navigation/UI | `templates/base.html`, `templates/corporate/command_center.html` | Corporate navigation and command center with canonical agent filtering/contracts | Render/test-client evidence; production user acceptance untested |
| n8n | Prototype in original dirty checkouts | Not integrated | Inactive workflow; dispatch and callback do not attest terminal success |

The original candidate was `C:\Users\SAMSUNG USER\.local\share\opencode\worktree\544f83\swift-otter` (detached, dirty, base `9e8d323f56e0bb1bc085d6fd72f7ddbfb6a866f6`). The isolated integration checkout is `C:\Users\SAMSUNG USER\.codex\worktrees\corporate-recovery\zendoc`, branch `codex/corporate-ai-recovery-20261211`. No changes were made to the candidate or other original worktrees.
