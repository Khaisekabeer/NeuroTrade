import { NextResponse } from 'next/server'
import { pythonGet, pythonPost } from '@/lib/python-proxy'

export const dynamic = 'force-dynamic'
export const runtime = 'nodejs'

export async function GET() {
  const data = await pythonGet('/api/llm/config')
  return NextResponse.json(data || { error: 'Backend offline' }, { status: data ? 200 : 503 })
}

export async function POST(request: Request) {
  const body = await request.json()
  const data = await pythonPost('/api/llm/config', body)
  return NextResponse.json(data || { error: 'Backend offline' }, { status: data ? 200 : 503 })
}
