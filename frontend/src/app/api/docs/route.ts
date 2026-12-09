import { NextResponse } from 'next/server'
import { pythonGet, pythonPost } from '@/lib/python-proxy'

export const dynamic = 'force-dynamic'
export const runtime = 'nodejs'

export async function GET() {
  const data = await pythonGet('/api/docs')
  return NextResponse.json(data || { content: '', error: 'Backend offline' }, { status: data ? 200 : 503 })
}

export async function POST(req: Request) {
  const body = await req.json().catch(() => ({}))
  if (body?.action === 'reset') {
    const data = await pythonPost('/api/docs/reset', {})
    return NextResponse.json(data || { ok: false, error: 'Backend offline' }, { status: data ? 200 : 503 })
  }
  const data = await pythonPost('/api/docs', { content: body?.content ?? '' })
  return NextResponse.json(data || { ok: false, error: 'Backend offline' }, { status: data ? 200 : 503 })
}
