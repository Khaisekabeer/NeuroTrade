import { NextResponse } from 'next/server'
import { pythonDelete, pythonGet, pythonPost } from '@/lib/python-proxy'

export const dynamic = 'force-dynamic'
export const runtime = 'nodejs'

export async function GET() {
  const data = await pythonGet('/api/strategies')
  return NextResponse.json(data || { strategies: [] })
}

export async function POST(req: Request) {
  const body = await req.json()
  if (body?.action === 'backtest') {
    const data = await pythonPost('/api/strategies/backtest', body)
    return NextResponse.json(data)
  }
  if (body?.action === 'toggle' && body?.id) {
    const data = await pythonPost(`/api/strategies/${encodeURIComponent(body.id)}/toggle`, {
      active: Boolean(body.active),
    })
    return NextResponse.json(data)
  }
  const data = await pythonPost('/api/strategies', body)
  return NextResponse.json(data)
}

export async function DELETE(req: Request) {
  const { searchParams } = new URL(req.url)
  const id = searchParams.get('id')
  if (!id) return NextResponse.json({ ok: false, error: 'id required' }, { status: 400 })
  const data = await pythonDelete(`/api/strategies/${encodeURIComponent(id)}`)
  return NextResponse.json(data)
}
