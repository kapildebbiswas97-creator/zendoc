# Vercel Preview Acceptance Report

## Project evidence

- Existing project: `kapildebbiswas97-creator-zendoc` (`prj_x7gtJ06S6PhBwd0NeJqsDXrnb720`), framework Flask, Node 24.x.
- Existing latest deployment at investigation start was the prior `codex/vercel-native-flask` deployment, not this branch. Preview SSO protection is enabled.
- Only preview environment keys visible in the connected project were `ZENDOC_ENV`, `ZENDOC_STORAGE_PROVIDER`, and a private Blob token scoped to the prior native-Flask branch. No `DATABASE_URL`, Google AI key, SMTP, TURN, or payment credentials were present. No secret values are included here.
- New deployment result: **pending** until this branch is pushed and Vercel completes a build.

## Integration changes

Added root `app.py` and `.python-version` for the Flask runtime, Vercel TypeScript functions for `/api/ai/chat` and `/api/ai/structured`, and a single `vercel.ts` config. The previous config rewrote traffic to an external origin and disabled Git deployments; it has been replaced with native app/function configuration.

## Acceptance matrix

| Check | Status | Evidence |
|---|---|---|
| Local TypeScript build | VERIFIED | `npm run build` passed. |
| Vercel Git deployment from this branch | NOT RUN | Requires branch push and platform build. |
| Flask runtime/build | UNTESTED | No Vercel build result for this commit. |
| API route routing/stream | UNTESTED | No deployment runtime. |
| Durable database connectivity | BLOCKED | No preview `DATABASE_URL` configured. |
| Real AI provider | BLOCKED | No Google API key configured; cloud route remains disabled. |
| Auth, two-user workflow, corporate dashboard | UNTESTED | No acceptance credentials or deployment runtime. |
| Mobile responsiveness | UNTESTED | No browser acceptance run against this branch. |

Do not treat the existing prior-branch deployment as acceptance evidence for this code.
