# ZENDOC Online AI Implementation Report

**Date:** 2026-12-11
**Branch:** `codex/online-ai-automation-20261211`
**Base:** `cdb6eadd1a196f1e286b6277f8068ce1d2aeb156`

## Implemented

- Added Vercel AI SDK `ai@7.1.4`, `@ai-sdk/google@4.0.137`, and `zod@4.6.7`, pinned with `package-lock.json`.
- Added the native Flask Vercel entry point (`app.py`, `.python-version`) and TypeScript functions for streamed chat (`/api/ai/chat`) and structured output (`/api/ai/structured`).
- The streaming route uses server-side Google credentials, limits responses to 700 output tokens and three model/tool steps, reports the actual provider/model, and attempts no paid or alternate provider fallback.
- The model can call one schema-validated, bounded tool: search of ZENDOC's curated, provenance-bearing product facts. No filesystem, shell, database, payment, corporate-delegation or external web-search tool is exposed.
- Flask authenticates the user session, checks CSRF and conversation ownership, rejects health-sensitive/personal input before provider context is built, restricts prior turns, rate-limits to 20 online requests per user per day, and persists completed output to existing user-owned conversation history. An idempotency record prevents duplicate completion writes.
- Online AI defaults off and requires both `ZENDOC_AI_FREE_TIER_ONLY=true` and `GOOGLE_GENERATIVE_AI_API_KEY`. The UI identifies the actual provider/model and offers an explicit local-guidance fallback after a provider error.
- Native Vercel Flask runtime paths now target writable `/tmp/zendoc`; Vercel hosts default to production security unless a branch-scoped environment explicitly declares a protected preview.
- Existing Doctor AI and deterministic ZENDOC flows remain available. No clinical cloud inference was enabled.

## Verification and limits

- `npm run build` (TypeScript type check): passed, exit code 0.
- Python AST syntax checks: passed.
- Direct authenticated route smoke: prepare returned curated context; completion persisted once; retry returned idempotent success.
- Vercel preview startup/routing: follow-up deployment returned HTTP 200 for `/` and `/corporate`; both online AI paths route as POST-only functions. Unauthenticated corporate access resolves to sign-in.
- Three focused pytest cases reached `... [100%]`, but the Windows test command did not return a final summary/exit code. They are not counted as a confirmed green suite.
- No Google key is configured. Real model inference, streaming against Google, tool invocation by a model, structured generation, provider outage behavior, and preview runtime are untested.
- Conversation history is user-specific; this does not implement a separate long-term memory store. Web retrieval and citations from external sources are not implemented.
- The corporate CEO/delegation engine and tool catalog are preserved but are not connected to the new model route. Model-driven corporate execution and durable automation are not complete.

## Provider terms

Google's current pricing page lists standard Gemini 3.5 Flash-Lite input/output as free tier and separately lists paid rates; the free tier may use submitted content to improve Google products. Free quota availability depends on the Google project/account. Only enable this in a dedicated project confirmed to have no billing account attached, and do not send sensitive data. [Google Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing)
