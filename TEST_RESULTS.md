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
