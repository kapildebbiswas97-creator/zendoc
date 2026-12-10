import { createGoogleGenerativeAI } from '@ai-sdk/google'
import { isStepCount, streamText, tool } from 'ai'
import { z } from 'zod'

const MODEL = 'gemini-3.5-flash-lite'

function originFor(request: Request): string {
  const deployment = process.env.VERCEL_URL
  return deployment ? `https://${deployment}` : new URL(request.url).origin
}

async function flaskPost(request: Request, path: string, payload: unknown) {
  const origin = originFor(request)
  return fetch(`${origin}${path}`, {
    method: 'POST',
    headers: {
      'content-type': 'application/json',
      cookie: request.headers.get('cookie') || '',
      'x-csrf-token': request.headers.get('x-csrf-token') || '',
      origin,
    },
    body: JSON.stringify(payload),
    cache: 'no-store',
  })
}

const Input = z.object({
  message: z.string().trim().min(1).max(3000),
  conversation_id: z.number().int().positive().nullable().optional(),
  csrf_token: z.string().min(20).max(200),
  mode: z.literal('zendoc'),
}).strict()

export async function POST(request: Request): Promise<Response> {
  if (process.env.ZENDOC_AI_FREE_TIER_ONLY !== 'true' || !process.env.GOOGLE_GENERATIVE_AI_API_KEY) {
    return Response.json({ error: 'Online AI is disabled. Configure a verified free-tier-only Google project to enable it.' }, { status: 503 })
  }
  const parsed = Input.safeParse(await request.json().catch(() => null))
  if (!parsed.success) return Response.json({ error: 'Invalid chat request.' }, { status: 400 })
  if (parsed.data.csrf_token !== request.headers.get('x-csrf-token')) return Response.json({ error: 'Invalid request token.' }, { status: 400 })

  const prepared = await flaskPost(request, '/api/v1/ai/sdk/prepare', {
    message: parsed.data.message,
    conversation_id: parsed.data.conversation_id ?? null,
    mode: parsed.data.mode,
  })
  if (!prepared.ok) return new Response(await prepared.text(), { status: prepared.status, headers: { 'content-type': 'application/json' } })
  const context = z.object({
    request_id: z.string().uuid(),
    conversation_id: z.number().int().positive(),
    messages: z.array(z.object({ role: z.enum(['user', 'assistant']), content: z.string().max(3000) })).max(20),
    knowledge: z.array(z.object({ knowledge_id: z.string(), topic: z.string(), text: z.string(), provenance: z.string() })).max(5),
  }).safeParse(await prepared.json())
  if (!context.success) return Response.json({ error: 'ZENDOC returned an invalid authorized context.' }, { status: 502 })

  const model = createGoogleGenerativeAI({ apiKey: process.env.GOOGLE_GENERATIVE_AI_API_KEY })(MODEL)
  const facts = context.data.knowledge
  const result = streamText({
    model,
    system: [
      'You are ZENDOC AI, a platform navigation assistant. Answer only public, non-personal ZENDOC questions.',
      'Do not provide diagnosis, medical or mental-health advice, or ask for account details. Direct users to Doctor AI or the relevant private feature.',
      'Never claim to perform an action. Explain existing capabilities only. Cite knowledge IDs when using supplied facts.',
      'Google free-tier requests may be used to improve provider products. The application blocks health-sensitive and personal prompts before this request.',
      `Approved ZENDOC reference facts: ${JSON.stringify(facts)}`,
    ].join('\n'),
    messages: context.data.messages,
    maxOutputTokens: 700,
    tools: {
      searchZendocKnowledge: tool({
        description: 'Search approved public ZENDOC product facts for this conversation.',
        inputSchema: z.object({ query: z.string().trim().min(1).max(120) }),
        execute: async ({ query }) => {
          const words = new Set(query.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean))
          return facts.map((fact) => ({
            fact,
            score: fact.text.toLowerCase().split(/[^a-z0-9]+/).filter((word) => words.has(word)).length,
          })).filter(({ score }) => score > 0).sort((left, right) => right.score - left.score).slice(0, 3)
            .map(({ fact }) => ({ id: fact.knowledge_id, text: fact.text, source: fact.provenance }))
        },
      }),
    },
    stopWhen: isStepCount(3),
    onError: ({ error }) => console.error('ZENDOC AI SDK stream failed', error instanceof Error ? error.name : 'provider_error'),
    onFinish: async ({ text }) => {
      if (!text.trim()) return
      const saved = await flaskPost(request, '/api/v1/ai/sdk/complete', {
        request_id: context.data.request_id,
        output: text.slice(0, 20000),
        provider: 'google',
        model: MODEL,
      })
      if (!saved.ok) console.error('ZENDOC AI response persistence failed', saved.status)
    },
  })

  return result.toTextStreamResponse({
    headers: {
      'cache-control': 'no-store',
      'x-zendoc-provider': 'google',
      'x-zendoc-model': MODEL,
      'x-zendoc-conversation-id': String(context.data.conversation_id),
      'x-zendoc-request-id': context.data.request_id,
    },
  })
}
