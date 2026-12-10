# Corporate Recovery Report

**Assessment date:** 2026-12-11 (Asia/Calcutta)
**Integration branch:** `codex/corporate-ai-recovery-20261211`
**Base commit:** `9e8d323f56e0bb1bc085d6fd72f7ddbfb6a866f6`
**Scope:** Isolated recovery and integration of the existing corporate candidate. No push or deployment.

## Result

Integrated the uncommitted `swift-otter` corporate implementation into a new clean worktree and reconciled its registry to **9 departments, 1 CEO, 8 executives, and 24 specialists**. The existing candidate already supplied the department descriptions, tools, task/approval engine, routes, schema, command-center template, and tests. The eight executive entries were promoted from existing department role definitions; no new departments or specialist roles were invented.

Source candidate: `C:\Users\SAMSUNG USER\.local\share\opencode\worktree\544f83\swift-otter`, detached at base commit `9e8d323f56e0bb1bc085d6fd72f7ddbfb6a866f6`. Its uncommitted corporate files were preserved in place and copied to the new branch. A source preservation archive is recorded at `C:\Users\SAMSUNG USER\Documents\Codex\2026-12-10\files-pasted-by-the-user-codex\outputs\CORPORATE_SOURCE_PRESERVATION_20261211.zip`.

## Recovered and integrated

- Authoritative registry, executive roles and output contracts in `zendoc/corporate/organization.py`.
- Persisted CEO → executive → specialist delegation, dependencies, bounded retries/backoff, truthful unsupported-work dead letters, and omission reporting in `zendoc/corporate/engine.py`.
- Additive schema initialization and canonical registry seeding in `zendoc/corporate/schema.py`.
- Startup/route/schema wiring in `zendoc/__init__.py`; owner command-center navigation and canonical-agent UI in `templates/base.html` and `templates/corporate/command_center.html`.
- Corporate tests in `tests/test_corporate_os_v1.py`.

The n8n prototype was not integrated: its workflow was inactive and HTTP dispatch did not prove terminal execution; the callback signature expression and sent body did not have demonstrated byte equivalence. Internal registered tools are the supported boundary in this branch, and external actions remain human-gated.

## Verification and limits

Focused corporate suite: **21 passed**. JavaScript suite: **6 passed**. `pip check`: **no broken requirements**. Full collection is blocked by three PostgreSQL test modules because psycopg/libpq cannot load under Windows Application Control. Excluding those three modules: **1,466 passed, 38 failed**; the suite is not green and some visible traces showed shared API-token setup failures. Do not infer all failures are pre-existing. Production build/dependency installation, live PostgreSQL, external provider, restart, backup/restore, and real-user acceptance remain unverified or blocked; see `TEST_RESULTS.md` and `PRODUCTION_READINESS_REPORT.md`.

Keep `ZENDOC_REQUIRE_DURABLE_DATABASE=true` and `ZENDOC_PERSISTENCE_VERIFIED=false`. The base `render.yaml` incorrectly had the latter set to true; this branch changes it to false and updates the release-gate assertion. Do not change it until durable persistence is proven.

## Git and preservation

All original dirty checkouts, including `Documents\zendoc` and `swift-otter`, were left unchanged. The integration worktree is `C:\Users\SAMSUNG USER\.codex\worktrees\corporate-recovery\zendoc`. No merge, cherry-pick, push, deployment, or destructive cleanup was performed. Review and commit this branch only after reviewing its diff and running the documented checks.

## Next actions

1. Resolve the 38 full-suite failures and rerun all available tests in a policy-compliant writable environment.
2. Install production dependencies/build in the deployment-equivalent runtime and validate the production startup path.
3. Configure PostgreSQL, apply additive schema/migrations, run auth/owner/persistence acceptance, then prove restart survival.
4. Perform backup and restore to a disposable target before considering the persistence release gate.
5. Configure and exercise each external service and run two-user acceptance; record real evidence before any production claim.
