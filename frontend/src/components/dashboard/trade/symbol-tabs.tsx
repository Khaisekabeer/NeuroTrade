'use client'

import * as React from 'react'
import { useDashboard } from '@/lib/dashboard-store'
import { fmtPrice, fmtPctRaw } from '../layout/format'
import { toast } from 'sonner'
import { cn } from '@/lib/utils'

const TIMEFRAMES = ['1m', '5m', '15m', '1h', '4h', '1d']

export function SymbolTabs() {
  const activeSymbol = useDashboard((s) => s.activeSymbol)
  const setActiveSymbol = useDashboard((s) => s.setActiveSymbol)
  const ticks = useDashboard((s) => s.ticks)
  const status = useDashboard((s) => s.status)
  const setStatus = useDashboard((s) => s.setStatus)
  const product = useDashboard((s) => s.risk?.product ?? 'futures')
  const leverage = useDashboard((s) => s.risk?.leverage ?? 3)
  const [symbols, setSymbols] = React.useState<string[]>([])
  const [tfBusy, setTfBusy] = React.useState(false)

  const activeTf = status?.timeframe ?? '5m'

  React.useEffect(() => {
    const fetchSymbols = async () => {
      try {
        const res = await fetch('/api/symbols', { cache: 'no-store' })
        const data = await res.json().catch(() => ({}))
        if (data?.symbols && Array.isArray(data.symbols)) {
          const symList = data.symbols.map((s: any) => s.symbol)
          setSymbols(symList)
          if (symList.length > 0 && !symList.includes(activeSymbol)) {
            setActiveSymbol(symList[0])
          }
        }
      } catch {
        // ignore
      }
    }
    fetchSymbols()
    const iv = setInterval(fetchSymbols, 5000)
    return () => clearInterval(iv)
  }, [activeSymbol, setActiveSymbol])

  async function switchTimeframe(tf: string) {
    if (tf === activeTf || tfBusy) return
    setTfBusy(true)
    try {
      const res = await fetch('/api/timeframe', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ timeframe: tf }),
      })
      const data = await res.json().catch(() => ({}))
      if (data?.ok) {
        const sres = await fetch('/api/status', { cache: 'no-store' })
        const sdata = await sres.json().catch(() => null)
        if (sdata) setStatus(sdata)
        toast.success(`Switched timeframe → ${tf}`, {
          description: data.modelMatched
            ? `Matched trained ${tf} XGB+LSTM model · Chart & cycle timers synced`
            : `Chart & engine synced to ${tf} (using ${data.modelTimeframe || 'baseline'} ML fallback — train ${tf} in ML Lab)`,
        })
      }
    } finally {
      setTfBusy(false)
    }
  }

  return (
    <div className="h-9 border-b border-zinc-800/90 bg-zinc-950">
      <div className="mx-auto h-full max-w-[1920px] px-3 sm:px-4 flex items-center gap-1 overflow-x-auto">
        {symbols.map((symbol) => {
          const tick = ticks[symbol]
          const price = tick?.price ?? 0
          const change = tick?.change24h ?? 0
          const active = activeSymbol === symbol
          const up = change >= 0
          return (
            <button
              key={symbol}
              onClick={() => setActiveSymbol(symbol)}
              className={cn(
                'relative h-full inline-flex items-center gap-2 px-3 text-[11px] transition-colors shrink-0',
                active ? 'bg-zinc-900 text-zinc-100' : 'text-zinc-400 hover:text-zinc-200 hover:bg-zinc-900/50',
              )}
            >
              <span className="font-semibold tracking-tight">{symbol}</span>
              <span className="font-mono tabular-nums text-zinc-300">{price ? fmtPrice(price) : '—'}</span>
              <span className={cn('font-mono tabular-nums text-[10px]', up ? 'text-emerald-400' : 'text-rose-400')}>
                {up ? '+' : ''}{fmtPctRaw(change, 2)}
              </span>
              {active && <span className="absolute bottom-0 left-0 right-0 h-[2px] bg-emerald-400" />}
            </button>
          )
        })}
        {symbols.length === 0 && (
          <span className="text-[11px] text-zinc-500 px-2">Loading market feed…</span>
        )}

        {/* Synchronized Multi-Timeframe Switcher */}
        <div className="ml-auto flex items-center gap-2 shrink-0">
          <div className="flex items-center rounded border border-zinc-800 bg-zinc-900/80 p-0.5">
            {TIMEFRAMES.map((tf) => {
              const isAct = activeTf === tf
              return (
                <button
                  key={tf}
                  onClick={() => switchTimeframe(tf)}
                  disabled={tfBusy}
                  className={cn(
                    'px-2 py-0.5 text-[10px] font-mono font-semibold rounded transition-colors',
                    isAct ? 'bg-emerald-500/20 text-emerald-300' : 'text-zinc-500 hover:text-zinc-200',
                  )}
                  title={`Switch chart, agents, and ML model to ${tf}`}
                >
                  {tf}
                </button>
              )
            })}
          </div>
          <span className="hidden lg:inline px-2 py-0.5 rounded bg-zinc-900 border border-zinc-800 text-[10px] font-mono text-zinc-400 uppercase">
            {product === 'futures' ? `FUTURES ${leverage}x` : 'SPOT 1x'}
          </span>
        </div>
      </div>
    </div>
  )
}
