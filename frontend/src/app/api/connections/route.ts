import { NextResponse } from 'next/server'
import { pythonDelete, pythonGet, pythonPost } from '@/lib/python-proxy'

export const dynamic = 'force-dynamic'
export const runtime = 'nodejs'

export async function GET() {
  const data = await pythonGet('/api/connections')
  return NextResponse.json(data || { exchanges: [], credentials: [], db: { backend: 'offline' } })
}

export async function POST(req: Request) {
  const body = await req.json()
  if (body?.action === 'activate' && body?.id) {
    const data = await pythonPost(`/api/connections/${encodeURIComponent(body.id)}/activate`, {})
    return NextResponse.json(data)
  }
  const data = await pythonPost('/api/connections', body)
  return NextResponse.json(data)
}

export async function DELETE(req: Request) {
  const { searchParams } = new URL(req.url)
  const id = searchParams.get('id')
  if (!id) return NextResponse.json({ ok: false, error: 'id required' }, { status: 400 })
  const data = await pythonDelete(`/api/connections/${encodeURIComponent(id)}`)
  return NextResponse.json(data)
}
