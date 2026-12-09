import { NextResponse } from 'next/server'
import { pythonGet, pythonPost } from '@/lib/python-proxy'

export const dynamic = 'force-dynamic'
export const runtime = 'nodejs'

export async function GET() {
  const data = await pythonGet('/api/safeguards')
  return NextResponse.json(data || { ok: false, error: 'Backend offline' })
}

export async function POST(req: Request) {
  const body = await req.json()
  const action = body?.action

  if (action === 'killSwitch') {
    const data = await pythonPost('/api/kill-switch', {
      active: body.active,
      closeAll: body.closeAll,
      reason: body.reason,
    })
    return NextResponse.json(data)
  }

  if (action === 'reconcile') {
    const data = await pythonPost('/api/reconcile', {})
    return NextResponse.json(data)
  }

  if (action === 'alertsConfig') {
    const data = await pythonPost('/api/alerts/config', body)
    return NextResponse.json(data)
  }

  if (action === 'alertsTest') {
    const data = await pythonPost('/api/alerts/test', {})
    return NextResponse.json(data)
  }

  return NextResponse.json({ ok: false, error: 'Unknown safeguards action' }, { status: 400 })
}
