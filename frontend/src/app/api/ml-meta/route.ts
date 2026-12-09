import { NextResponse } from 'next/server'
import { pythonGet, pythonPost } from '@/lib/python-proxy'

export const dynamic = 'force-dynamic'
export const runtime = 'nodejs'

export async function GET() {
  const data = await pythonGet('/api/ml/meta')
  return NextResponse.json(
    data || {
      activeTimeframe: '5m',
      supportedTimeframes: ['1m', '5m', '15m', '1h', '4h', '1d'],
      modelsLoaded: { xgb: false, lstm: false },
      featureCols: [],
      metadata: {},
      timeframeMatrix: [],
      timeseries: [],
      trainingJob: { running: false, status: 'idle' },
    },
  )
}

export async function POST(req: Request) {
  const body = await req.json().catch(() => ({}))
  if (body?.action === 'train') {
    const data = await pythonPost('/api/ml/train', body)
    return NextResponse.json(data || { ok: false })
  }
  const data = await pythonPost('/api/ml/reload', {})
  return NextResponse.json(data || { ok: false })
}
