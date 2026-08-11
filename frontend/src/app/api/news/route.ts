import { NextResponse } from 'next/server'
import { pythonGet } from '@/lib/python-proxy'

export async function GET(request: Request) {
  const { searchParams } = new URL(request.url)
  const symbol = searchParams.get('symbol')
  
  if (!symbol) {
    return NextResponse.json({ error: 'Symbol required' }, { status: 400 })
  }

  const data = await pythonGet(`/api/news?symbol=${symbol}`)
  return NextResponse.json(data || { headlines: [], count: 0 })
}
