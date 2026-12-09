import { NextResponse } from 'next/server'
import { pythonGet, pythonPost } from '@/lib/python-proxy'

export const dynamic = 'force-dynamic'
export const runtime = 'nodejs'

export async function GET(req: Request) {
  const { searchParams } = new URL(req.url)
  const action = searchParams.get('action') || 'presets'
  const source = searchParams.get('source') || 'auto'

  if (action === 'search') {
    const q = searchParams.get('q') || ''
    const limit = searchParams.get('limit') || '20'
    const qs = new URLSearchParams({ q, source, limit }).toString()
    const data = await pythonGet(`/api/portfolio/search?${qs}`)
    return NextResponse.json(data || { ok: false, query: q, source, results: [] })
  }

  const refresh = searchParams.get('refresh') === 'true' ? 'true' : 'false'
  const qs = new URLSearchParams({ source, refresh }).toString()
  const data = await pythonGet(`/api/portfolio/presets?${qs}`)
  return NextResponse.json(
    data || {
      presets: {},
      tickers: [],
      sources: [],
      watchlistSymbols: [],
      history: [],
    },
  )
}

export async function POST(req: Request) {
  const body = await req.json()
  const data = await pythonPost('/api/portfolio/optimize', body)
  return NextResponse.json(data || { ok: false, error: 'Optimization failed' })
}
