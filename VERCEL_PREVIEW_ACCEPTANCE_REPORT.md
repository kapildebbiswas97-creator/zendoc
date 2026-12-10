# Vercel Preview Acceptance Report

## Project evidence

- Existing project: `kapildebbiswas97-creator-zendoc` (`prj_x7gtJ06S6PhBwd0NeJqsDXrnb720`), framework Flask, Node 24.x.
- Existing latest deployment at investigation start was the prior `codex/vercel-native-flask` deployment, not this branch. Preview SSO protection is enabled.
- Only preview environment keys visible in the connected project were `ZENDOC_ENV`, `ZENDOC_STORAGE_PROVIDER`, and a private Blob token scoped to the prior native-Flask branch. No `DATABASE_URL`, Google AI key, SMTP, TURN, or payment credentials were present. No secret values are included here.
- Initial preview from commit `32020a88ee6020508a4d278d4b53837318907095`: Vercel build **READY**, but runtime **FAILED** on first Flask request because it tried to create `/var/task/uploads` on Vercel's read-only bundle.
- Fixed uploads, SQLite fallback, and backup paths to use `/tmp/zendoc`; restored fail-closed production defaults on hosted runtimes. A follow-up deployment is pending.
- Added branch-only preview variables `ZENDOC_ENV=development`, `ZENDOC_REQUIRE_DURABLE_DATABASE=true`, and `ZENDOC_PERSISTENCE_VERIFIED=false`. These apply only to this SSO-protected preview branch; no production variables were changed. Preview storage remains ephemeral.

## Integration changes

Added root `app.py` and `.python-version` for the Flask runtime, Vercel TypeScript functions for `/api/ai/chat` and `/api/ai/structured`, and a single `vercel.ts` config. The previous config rewrote traffic to an external origin and disabled Git deployments; it has been replaced with native app/function configuration.

## Acceptance matrix

| Check | Status | Evidence |
|---|---|---|
| Local TypeScript build | VERIFIED | `npm run build` passed. |
| Vercel Git build from this branch | VERIFIED | Initial Git deployment became `READY`; source SHA `32020a88ee6020508a4d278d4b53837318907095`. |
| Flask runtime/build | FAILED, fix pending deploy | Initial runtime invocation failed on `/var/task/uploads`; code now uses `/tmp/zendoc`. |
| API route routing | VERIFIED, partial | Both POST-only TypeScript endpoints returned expected 405 for GET. Streaming was not tested. |
| Durable database connectivity | BLOCKED | No preview `DATABASE_URL` configured. |
| Real AI provider | BLOCKED | No Google API key configured; cloud route remains disabled. |
| Auth, two-user workflow, corporate dashboard | UNTESTED | No acceptance credentials or deployment runtime. |
| Mobile responsiveness | UNTESTED | No browser acceptance run against this branch. |

The initial deployment routed both TypeScript API endpoints (GET returned 405, as expected for POST-only handlers) but Flask `/` and `/corporate` returned 500. Vercel runtime logs identified `OSError: [Errno 30] Read-only file system: '/var/task/uploads'`. The code correction uses `/tmp/zendoc` and was locally checked; its Vercel runtime has not yet been verified.

Do not treat the existing prior-branch deployment as acceptance evidence for this code.
