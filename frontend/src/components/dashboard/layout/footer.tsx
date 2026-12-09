'use client'

import * as React from 'react'
import { useDashboard } from '@/lib/dashboard-store'
import { LiveDot } from './panel'

function uptime(startedAt: number | undefined): string {
  if (!startedAt) return '—'
  const s = Math.max(0, Math.floor((Date.now() - startedAt) / 1000))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  return `${h}h ${m}m ${sec}s`
}

export function Footer() {
  const status = useDashboard((s) => s.status)
  const [up, setUp] = React.useState('—')

  React.useEffect(() => {
    const iv = setInterval(() => setUp(uptime(status?.startedAt)), 1000)
    return () => clearInterval(iv)
  }, [status?.startedAt])

  const connected = status?.connected ?? false
  const running = status?.engine?.running ?? false
  const dbBackend = status?.dbBackend ?? 'sqlite'

  return (
    <footer className="mt-auto h-7 border-t border-zinc-800/90 bg-zinc-950">
      <div className="mx-auto h-full max-w-[1920px] px-3 sm:px-4 flex items-center justify-between text-[10px] text-zinc-500">
        <div className="flex items-center gap-3">
          <span className="inline-flex items-center gap-1.5 text-zinc-400">
            <LiveDot color={connected ? 'emerald' : 'rose'} pulse={false} />
            {connected ? 'Connected' : 'Disconnected'}
          </span>
          <span className="text-zinc-800">|</span>
          <span className="text-amber-400/90 font-medium">PAPER SIMULATION</span>
          <span className="hidden sm:inline text-zinc-800">|</span>
          <span className="hidden sm:inline">
            DB: <span className="text-zinc-300 uppercase">{dbBackend}</span>
          </span>
          {status?.llmStats && (
            <>
              <span className="hidden md:inline text-zinc-800">|</span>
              <span className="hidden md:inline font-mono">
                AI:{' '}
                <span className={status.llmStats.costMode === 'full' ? 'text-amber-400' : 'text-emerald-400'}>
                  {status.llmStats.costMode === 'local_only'
                    ? '$0 LOCAL'
                    : status.llmStats.costMode === 'eco'
                      ? 'ECO'
                      : 'FULL'}
                </span>{' '}
                (
                {status.llmStats.dailyCallBudget > 0
                  ? `${status.llmStats.cloudCallsToday}/${status.llmStats.dailyCallBudget}`
                  : `${status.llmStats.cloudCallsToday} cloud · ${status.llmStats.ollamaCallsToday} local`}
                )
              </span>
            </>
          )}
        </div>
        <div className="flex items-center gap-3 font-mono tabular-nums">
          <span>Engine: <span className={running ? 'text-emerald-400' : 'text-zinc-400'}>{running ? 'RUN' : 'PAUSED'}</span></span>
          <span className="hidden sm:inline">Cycle #{status?.cycle ?? 0}</span>
          <span>{up}</span>
        </div>
      </div>
    </footer>
  )
}
