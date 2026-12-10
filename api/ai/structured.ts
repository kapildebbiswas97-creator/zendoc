import { createGoogleGenerativeAI } from '@ai-sdk/google'
import { generateText, Output } from 'ai'
import { z } from 'zod'

const MODEL = 'gemini-3.5-flash-lite'
const Input = z.object({
  message: z.string().trim().min(1).max(3000),
  conversation_id: z.number().int().positive().nullable().optional(),
  csrf_token: z.string().min(20).max(200),
  mode: z.literal('zendoc'),
}).strict()

function baseUrl(request: Request) {
  return process.env.VERCEL_URL ? `https://${process.env.VERCEL_URL}` : new URL(request.url).origin
}

async function callFlask(request: Request, path: string, payload: unknown) {
  const base = baseUrl(request)
  return fetch(`${base}${path}`, {
    method: 'POST',
    headers: {
      'content-type': 'application/json',
      cookie: request.headers.get('cookie') || '',
      'x-csrf-token': request.headers.get('x-csrf-token') || '',
      origin: base,
    },
    body: JSON.stringify(payload),
    cache: 'no-store',
  })
}

export async function POST(request: Request): Promise<Response> {
  if (process.env.ZENDOC_AI_FREE_TIER_ONLY !== 'true' || !process.env.GOOGLE_GENERATIVE_AI_API_KEY) {
    return Response.json({ error: 'Online AI is disabled. Configure a verified free-tier-only Google project to enable it.' }, { status: 503 })
  }
  const input = Input.safeParse(await request.json().catch(() => null))
  if (!input.success) return Response.json({ error: 'Invalid structured request.' }, { status: 400 })
  if (input.data.csrf_token !== request.headers.get('x-csrf-token')) return Response.json({ error: 'Invalid request token.' }, { status: 400 })

  const prepared = await callFlask(request, '/api/v1/ai/sdk/prepare', {
    message: input.data.message,
    conversation_id: input.data.conversation_id ?? null,
    mode: 'zendoc',
  })
  if (!prepared.ok) return new Response(await prepared.text(), { status: prepared.status, headers: { 'content-type': 'application/json' } })
  const data = z.object({
    request_id: z.string().uuid(),
    conversation_id: z.number().int().positive(),
    messages: z.array(z.object({ role: z.enum(['user', 'assistant']), content: z.string().max(3000) })).max(20),
    knowledge: z.array(z.object({ knowledge_id: z.string(), topic: z.string(), text: z.string(), provenance: z.string() })).max(5),
  }).safeParse(await prepared.json())
  if (!data.success) return Response.json({ error: 'ZENDOC returned an invalid authorized context.' }, { status: 502 })

  try {
    const result = await generateText({
      model: createGoogleGenerativeAI({ apiKey: process.env.GOOGLE_GENERATIVE_AI_API_KEY })(MODEL),
      output: Output.object({ schema: z.object({
        answer: z.string().min(1).max(12000),
        sources: z.array(z.object({ knowledge_id: z.string(), provenance: z.string() })).max(5),
        capability_boundary: z.enum(['explanation_only']),
      }) }),
      system: 'Respond only to public ZENDOC platform questions. Never answer personal or clinical health requests or claim to execute an action. Use only approved facts. Google free-tier prompts may be used to improve provider products.',
      prompt: JSON.stringify({ messages: data.data.messages, approved_facts: data.data.knowledge }),
      maxOutputTokens: 800,
    })
    if (!result.output) throw new Error('Model returned no structured object')
    const persisted = await callFlask(request, '/api/v1/ai/sdk/complete', {
      request_id: data.data.request_id,
      output: result.output.answer,
      provider: 'google',
      model: MODEL,
    })
    if (!persisted.ok) return Response.json({ error: 'The answer could not be saved to your conversation.' }, { status: 502 })
    return Response.json({
      ...result.output,
      provider: 'Google Gemini API',
      model: MODEL,
      conversation_id: data.data.conversation_id,
    }, { headers: { 'cache-control': 'no-store' } })
  } catch (error) {
    console.error('ZENDOC AI structured generation failed', error instanceof Error ? error.name : 'provider_error')
    return Response.json({ error: 'The configured model provider failed. No fallback inference was attempted.' }, { status: 502 })
  }
}
