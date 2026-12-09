import { NextResponse } from 'next/server'
import { pythonDelete, pythonGet } from '@/lib/python-proxy'

export const dynamic = 'force-dynamic'
export const runtime = 'nodejs'

export async function GET() {
  const data = await pythonGet('/api/debug')
  return NextResponse.json(data || { entries: [], total: 0, bitgetConfigured: false, bitgetDemo: true })
}

export async function DELETE() {
  const data = await pythonDelete('/api/debug')
  return NextResponse.json(data || { ok: false })
}
