# AI Provider Configuration

## Current provider path

The online Vercel route uses Vercel AI SDK `7.1.4` with `@ai-sdk/google@4.0.137`, pinned model `gemini-3.5-flash-lite`, and Zod `4.6.7`. Provider keys remain server-side.

The route stays disabled unless both environment values are present:

```text
ZENDOC_AI_FREE_TIER_ONLY=true
GOOGLE_GENERATIVE_AI_API_KEY=<server-side Google AI Studio key>
```

Before enabling, create/use a Google AI Studio project with **no billing account attached** and verify its standard free tier and quota in that account. The flag is an operator guard, not a technical guarantee against charges if attached to a paid Google project. No Google key was found in the Vercel preview environment, and no provider call was made.

Google currently lists standard Gemini 3.5 Flash-Lite input and output as free tier and notes that free-tier content may be used to improve its products. Quotas, model availability, and terms can change; recheck before enabling. [Current Google pricing and terms](https://ai.google.dev/gemini-api/docs/pricing)

## Guardrails

- Health/personal content is blocked before provider context creation. The assistant is limited to public platform-navigation questions.
- Model is pinned in code; no model override or fallback routing is accepted by Flask persistence.
- No web grounding is enabled, so there are no search-tool charges or unsupported live-source claims.
- Provider failures return an honest error and make no automatic alternate or paid inference request. Users can explicitly submit through the local deterministic path.
- `GOOGLE_GENERATIVE_AI_API_KEY` must be added as a Vercel Preview secret only after reviewing project billing status. Never add it to client-exposed `NEXT_PUBLIC_*` variables or commit it.
- `ZENDOC_REQUIRE_DURABLE_DATABASE=true` and `ZENDOC_PERSISTENCE_VERIFIED=false` remain the production persistence gate.

## Interchangeability

Provider selection is currently deliberately fixed to Google for this guarded route. The SDK supports provider adapters, but no second online provider has been implemented or tested. Existing Python local/model-router pathways remain separate and unchanged.
