'use client'

import * as React from 'react'
import { useDashboard, SYMBOL_TO_TV } from '@/lib/dashboard-store'
import { fmtPrice, fmtPctRaw, signalBg } from '../layout/format'
import { Panel } from '../layout/panel'
import { Loader2 } from 'lucide-react'
import { cn } from '@/lib/utils'

declare global {
  interface Window {
    TradingView?: any
  }
}

function loadTvScript(): Promise<void> {
  if (typeof window === 'undefined') return Promise.resolve()
  if (window.TradingView) return Promise.resolve()
  const existing = document.querySelector('script[src*="tradingview.com/tv.js"]')
  if (existing && (window as any).__tvScriptPromise) {
    return (window as any).__tvScriptPromise
  }
  const p = new Promise<void>((resolve, reject) => {
    const s = document.createElement('script')
    s.src = 'https://s3.tradingview.com/tv.js'
    s.async = true
    s.onload = () => resolve()
    s.onerror = () => reject(new Error('failed to load tv.js'))
    document.head.appendChild(s)
  })
  ;(window as any).__tvScriptPromise = p
  return p
}

const TV_INTERVAL_MAP: Record<string, string> = {
  '1m': '1',
  '5m': '5',
  '15m': '15',
  '1h': '60',
  '4h': '240',
  '1d': 'D',
}

export function TradingViewChart() {
  const activeSymbol = useDashboard((s) => s.activeSymbol)
  const decisions = useDashboard((s) => s.decisions)
  const tick = useDashboard((s) => s.ticks[s.activeSymbol])
  const activeTf = useDashboard((s) => s.status?.timeframe ?? '5m')
  const tvInterval = TV_INTERVAL_MAP[activeTf] ?? '5'

  const widgetRef = React.useRef<any>(null)
  const [loading, setLoading] = React.useState(true)
  const [failed, setFailed] = React.useState(false)
  const tvSymbol = SYMBOL_TO_TV[activeSymbol] ?? 'BITGET:BTCUSDT'
  const containerId = React.useMemo(
    () => `tv_chart_${activeSymbol.replace(/[^a-z0-9]/gi, '_').toLowerCase()}_${tvInterval}`,
    [activeSymbol, tvInterval],
  )

  const latestDecision = React.useMemo(
    () => decisions.find((d) => d.symbol === activeSymbol) ?? null,
    [decisions, activeSymbol],
  )

  React.useEffect(() => {
    let cancelled = false
    let retryCount = 0
    setLoading(true)
    setFailed(false)

    const createWidget = () => {
      if (cancelled) return
      if (!window.TradingView) {
        if (retryCount++ < 20) setTimeout(createWidget, 150)
        else {
          setFailed(true)
          setLoading(false)
        }
        return
      }
      const el = document.getElementById(containerId)
      if (!el || el.offsetWidth === 0) {
        if (retryCount++ < 20) setTimeout(createWidget, 150)
        else {
          setFailed(true)
          setLoading(false)
        }
        return
      }
      if (widgetRef.current) {
        try {
          widgetRef.current.remove?.()
        } catch {
          /* ignore */
        }
        widgetRef.current = null
      }
      el.innerHTML = ''
      try {
        const widget = new window.TradingView.widget({
          autosize: true,
          symbol: tvSymbol,
          interval: tvInterval,
          timezone: 'Etc/UTC',
          theme: 'dark',
          style: '1',
          locale: 'en',
          toolbar_bg: '#18181b',
          enable_publishing: false,
          hide_top_toolbar: false,
          hide_legend: false,
          allow_symbol_change: false,
          save_image: false,
          backgroundColor: '#09090b',
          gridColor: 'rgba(63, 63, 70, 0.35)',
          container_id: containerId,
        })
        widgetRef.current = widget
        setTimeout(() => {
          if (!cancelled) setLoading(false)
        }, 1200)
      } catch {
        if (!cancelled) {
          setFailed(true)
          setLoading(false)
        }
      }
    }

    loadTvScript()
      .then(createWidget)
      .catch(() => {
        if (!cancelled) {
          setFailed(true)
          setLoading(false)
        }
      })

    return () => {
      cancelled = true
      if (widgetRef.current) {
        try {
          widgetRef.current.remove?.()
        } catch {
          /* ignore */
        }
        widgetRef.current = null
      }
    }
  }, [tvSymbol, tvInterval, containerId])

  const change = tick?.change24h ?? 0

  return (
    <Panel
      title={
        <span className="flex items-center gap-2.5">
          <span className="font-bold text-zinc-100">{activeSymbol || 'BTC/USDT'}</span>
          {tick && (
            <>
              <span className="font-mono tabular-nums text-[13px] font-semibold text-zinc-100">
                {fmtPrice(tick.price)}
              </span>
              <span className={cn('font-mono tabular-nums text-[11px]', change >= 0 ? 'text-emerald-400' : 'text-rose-400')}>
                {change >= 0 ? '+' : ''}{fmtPctRaw(change, 2)}
              </span>
            </>
          )}
        </span>
      }
      actions={
        latestDecision ? (
          <span className={cn('rounded border px-2 py-0.5 text-[10px] font-semibold', signalBg(latestDecision.signal))}>
            AI: {latestDecision.signal} {(latestDecision.confidence * 100).toFixed(0)}%
          </span>
        ) : null
      }
      noPad
      bodyClassName="relative p-0"
      className="h-[520px]"
    >
      <div id={containerId} className="absolute inset-0 h-full w-full" />
      {loading && (
        <div className="absolute inset-0 grid place-items-center bg-zinc-950/85">
          <div className="flex items-center gap-2 text-zinc-400">
            <Loader2 className="h-4 w-4 animate-spin text-emerald-400" />
            <span className="text-xs">Loading {tvSymbol}…</span>
          </div>
        </div>
      )}
      {failed && (
        <div className="absolute inset-0 grid place-items-center bg-[#131722]">
          <div className="text-center px-4">
            <div className="text-xs text-[#f6465d]">TradingView chart failed to load.</div>
            <button
              onClick={() => location.reload()}
              className="mt-2 rounded border border-[#2a2e39] px-2.5 py-1 text-[11px] text-[#eaecef] hover:bg-[#1e222d]"
            >
              Reload
            </button>
          </div>
        </div>
      )}
    </Panel>
  )
}
