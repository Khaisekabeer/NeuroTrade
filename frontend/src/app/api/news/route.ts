import { NextResponse } from 'next/server'
import { pythonGet } from '@/lib/python-proxy'

export const dynamic = 'force-dynamic'
export const runtime = 'nodejs'

export async function GET(request: Request) {
  const { searchParams } = new URL(request.url)
  const symbol = searchParams.get('symbol')
  const refresh = searchParams.get('refresh') === 'true'
  const q = searchParams.get('q') || ''

  if (!symbol) {
    return NextResponse.json({ error: 'Symbol required' }, { status: 400 })
  }

  const params = new URLSearchParams({ symbol })
  if (refresh) params.set('refresh', 'true')
  if (q.trim()) params.set('q', q.trim())

  const data = await pythonGet(`/api/news?${params.toString()}`)
  return NextResponse.json(data || { items: [], headlines: [], count: 0 })
}
