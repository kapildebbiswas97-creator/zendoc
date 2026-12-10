# Test Results

**Run context:** isolated worktree `C:\Users\SAMSUNG USER\.codex\worktrees\corporate-recovery\zendoc`, base `9e8d323f56e0bb1bc085d6fd72f7ddbfb6a866f6`, branch `codex/corporate-ai-recovery-20261211`.

| Command/check | Result | Notes |
|---|---|---|
| `python -m pytest -q -p no:cacheprovider tests/test_corporate_os_v1.py` | PASS, 21 | Registry counts/contracts, executive assignment, delegated execution trace, bounded retries, dead letter, offline PostgreSQL DDL translation. |
| `node --test tests/js/*.test.cjs` | PASS, 6 | 6 passed, 0 failed. |
| `python -m pip check` | PASS | No broken requirements. |
| `python -m pytest -q -p no:cacheprovider` | BLOCKED at collection | Three PostgreSQL modules fail during psycopg/libpq import: `test_postgres_libpq_env_v1.py`, `test_postgres_restore_env_v1.py`, `test_postgres_restore_tools_v1.py`; psycopg binary DLL blocked by Windows Application Control, no usable psycopg-c/system libpq. |
| Full suite excluding only those three modules | FAIL, 1,466 passed / 38 failed | Command: `python -m pytest -q -p no:cacheprovider --ignore=tests/test_postgres_libpq_env_v1.py --ignore=tests/test_postgres_restore_env_v1.py --ignore=tests/test_postgres_restore_tools_v1.py`. Visible failure traces included shared API-token setup `KeyError: 'token'`; failures are not waived or claimed pre-existing. |
| Corporate + release-gate tests | PASS, 38 | `python -m pytest -q -p no:cacheprovider tests/test_corporate_os_v1.py tests/test_release_gate_v1.py`; 38 passed in 54.81s after correcting the persistence flag and assertion. |
| Diff whitespace check | PASS | `git -c core.whitespace=cr-at-eol diff --check`; recognizes the repository's CRLF checkout (`core.autocrlf=true`). |
| Build / live database / external services / restart / backup restore / real users | NOT RUN or BLOCKED | No deployment-equivalent build, usable PostgreSQL, configured external credentials/services, restore target, or two-user acceptance environment. |

The broad Python run took about 29m36s. It was not rerun after the persistence config/test correction. Corporate and release-gate tests were rerun together after the correction.

## Online AI branch verification (2026-12-11)

**Run context:** isolated worktree `C:\Users\SAMSUNG USER\.codex\worktrees\online-ai-automation\zendoc`, branch `codex/online-ai-automation-20261211`, base `cdb6eadd1a196f1e286b6277f8068ce1d2aeb156`.

| Check | Result | Evidence |
|---|---|---|
| `npm install --ignore-scripts --no-audit --no-fund` | PASS | Installed pinned dependencies; generated `package-lock.json`. |
| `npm run build` | PASS | TypeScript type check; exit code 0. |
| Python AST parse (`zendoc/ai_chat_routes.py`, `zendoc/db.py`, new boundary tests) | PASS | All parsed successfully. |
| Vercel path and host-security smoke | PASS | `/tmp/zendoc` paths, production-by-default Vercel host normalization, and `REQUIRE_DURABLE_DATABASE=true` / `PERSISTENCE_VERIFIED=false`; exit code 0. |
| Direct authenticated AI boundary smoke | PASS | Public context prepared, completion persisted once, retry returned idempotent success; exit code 0. |
| `tests/test_ai_sdk_boundary.py` | PARTIAL | All three test cases reached `... [100%]`; pytest did not return a summary/exit code under this Windows runner. Not counted as a confirmed green suite. |
| Existing `tests/test_ai_chat_v2.py` | PARTIAL | Four test markers reached; runner did not return a summary/exit code. |
| Full Python suite | NOT COMPLETED | Attempt produced no collection/test output within the execution window and was stopped. Earlier baseline evidence remains: 1,466 passed / 38 failed when ignoring three PostgreSQL import modules; collection had three psycopg/libpq DLL errors. No failing assertions were weakened or skipped in this branch. |
| Google inference, streaming, model tool call, structured generation | BLOCKED | No Google key/free-tier project is configured. |
| Vercel preview acceptance | PARTIAL | Follow-up commit `066272a` is READY; `/` and `/corporate` return 200, AI POST-only routes return 405 on GET. No DB/provider/authenticated-flow verification. |

The direct smoke proves the Flask authorization/persistence boundary only. It does not prove real provider behavior or a full pytest pass.
