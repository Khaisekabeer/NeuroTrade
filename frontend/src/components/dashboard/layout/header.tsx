'use client'

import * as React from 'react'
import Link from 'next/link'
import {
  CandlestickChart,
  PieChart,
  Code2,
  Brain,
  SlidersHorizontal,
  BookOpen,
  Play,
  Square,
  Loader2,
  AlertTriangle,
  OctagonAlert,
} from 'lucide-react'
import { useDashboard } from '@/lib/dashboard-store'
import { LiveDot } from './panel'
import { fmtUsd, fmtPct, pnlColor } from './format'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog'
import { toast } from 'sonner'
import { cn } from '@/lib/utils'

export type WorkspaceTab = 'terminal' | 'portfolio' | 'strategies' | 'ml' | 'connections'

const NAV_ITEMS: { id: WorkspaceTab; label: string; icon: React.ReactNode }[] = [
  { id: 'terminal', label: 'Trade', icon: <CandlestickChart className="h-3.5 w-3.5" /> },
  { id: 'portfolio', label: 'Portfolio', icon: <PieChart className="h-3.5 w-3.5" /> },
  { id: 'strategies', label: 'Strategies', icon: <Code2 className="h-3.5 w-3.5" /> },
  { id: 'ml', label: 'ML Lab', icon: <Brain className="h-3.5 w-3.5" /> },
  { id: 'connections', label: 'Settings', icon: <SlidersHorizontal className="h-3.5 w-3.5" /> },
]

function ModeControl() {
  const status = useDashboard((s) => s.status)
  const setStatus = useDashboard((s) => s.setStatus)
  const risk = useDashboard((s) => s.risk)
  const [busy, setBusy] = React.useState(false)

  const mode = status?.mode ?? 'paper'
  const liveConfigured = status?.liveConfigured ?? false
  const isLive = mode === 'live'

  async function switchTo(target: 'paper' | 'live') {
    if (target === mode) return
    setBusy(true)
    try {
      const res = await fetch('/api/mode', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: target }),
      })
      const data = await res.json().catch(() => ({}))
      if (data?.ok) {
        const sres = await fetch('/api/status')
        setStatus(await sres.json())
        toast.success(target === 'live' ? 'Switched to LIVE trading' : 'Switched to PAPER mode')
      } else {
        toast.error('Mode switch blocked', { description: data?.error || 'Configure API keys first' })
      }
    } finally {
      setBusy(false)
    }
  }

  if (isLive) {
    return (
      <button
        onClick={() => switchTo('paper')}
        disabled={busy}
        className="inline-flex items-center gap-1.5 rounded border border-rose-500/50 bg-rose-500/15 px-2 py-1 text-[11px] font-semibold text-rose-400 hover:bg-rose-500/25"
      >
        <LiveDot color="rose" pulse /> LIVE
      </button>
    )
  }

  if (!liveConfigured) {
    return (
      <span
        title="Paper trading simulation — zero real funds at risk"
        className="inline-flex items-center rounded border border-zinc-800 bg-zinc-900 px-2 py-1 text-[11px] font-semibold text-amber-400"
      >
        PAPER
      </span>
    )
  }

  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>
        <button
          disabled={busy}
          className="inline-flex items-center rounded border border-zinc-800 bg-zinc-900 px-2 py-1 text-[11px] font-semibold text-amber-400 hover:border-rose-500/60"
        >
          PAPER
        </button>
      </AlertDialogTrigger>
      <AlertDialogContent className="bg-zinc-900 border-zinc-800 max-w-md">
        <AlertDialogHeader>
          <AlertDialogTitle className="text-zinc-100 flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 text-rose-400" /> Switch to LIVE trading?
          </AlertDialogTitle>
          <AlertDialogDescription className="text-zinc-400">
            Real orders will route to your configured exchange ({risk?.product ?? 'futures'}). Confirm only when ready.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel className="bg-zinc-800 border-zinc-700 text-zinc-200">Stay on Paper</AlertDialogCancel>
          <AlertDialogAction onClick={() => switchTo('live')} className="bg-rose-600 hover:bg-rose-700 text-white">
            Go LIVE
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

export function Header({
  workspace,
  onWorkspaceChange,
}: {
  workspace: WorkspaceTab
  onWorkspaceChange: (w: WorkspaceTab) => void
}) {
  const portfolio = useDashboard((s) => s.portfolio)
  const status = useDashboard((s) => s.status)
  const setStatus = useDashboard((s) => s.setStatus)
  const [engineBusy, setEngineBusy] = React.useState(false)
  const [killBusy, setKillBusy] = React.useState(false)

  const equity = portfolio?.equity ?? 100000
  const dayPnl = portfolio?.dayPnl ?? 0
  const dayPnlPct = portfolio?.dayPnlPct ?? 0
  const engineRunning = status?.engine?.running ?? false
  const connected = status?.connected ?? false
  const killActive = status?.safeguards?.killSwitch?.active ?? false

  async function runKillSwitch(active: boolean, closeAll = false) {
    setKillBusy(true)
    try {
      const res = await fetch('/api/safeguards', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action: 'killSwitch',
          active,
          closeAll,
          reason: active ? 'Emergency halt from top bar' : '',
        }),
      })
      const data = await res.json().catch(() => ({}))
      const sres = await fetch('/api/status')
      setStatus(await sres.json())
      if (data?.ok) {
        if (active) {
          toast.error('EMERGENCY KILL SWITCH ENGAGED', {
            description: closeAll
              ? `All new orders blocked · Closed ${data.closedPositions ?? 0} position(s)`
              : 'All new orders blocked immediately',
          })
        } else {
          toast.success('Kill switch released — normal risk gates active')
        }
      }
    } finally {
      setKillBusy(false)
    }
  }

  async function toggleEngine() {
    setEngineBusy(true)
    const action = engineRunning ? 'stop' : 'start'
    try {
      await fetch('/api/engine', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action }),
      })
      const sres = await fetch('/api/status')
      setStatus(await sres.json())
      toast.success(action === 'stop' ? 'Bot paused' : 'Bot started')
    } catch (e: any) {
      toast.error('Engine control failed', { description: e?.message })
    } finally {
      setEngineBusy(false)
    }
  }

  return (
    <header className="sticky top-0 z-40 h-12 border-b border-zinc-800/90 bg-zinc-950/95 backdrop-blur">
      <div className="mx-auto h-full max-w-[1920px] px-3 sm:px-4 flex items-center justify-between gap-4">
        {/* Left: Official NeuroTrade Logo + Inline Navigation */}
        <div className="flex items-center gap-5 h-full min-w-0">
          <button
            onClick={() => onWorkspaceChange('terminal')}
            className="flex items-center gap-2.5 shrink-0 focus:outline-none group"
          >
            <img
              src="/logo.svg"
              alt="NeuroTrade Logo"
              className="h-8 w-8 rounded-lg shrink-0"
            />
            <span className="text-[14px] font-bold tracking-tight text-zinc-50">
              NEURO <span className="text-emerald-400">TRADE</span>
            </span>
          </button>

          <nav className="flex items-center h-full gap-1 overflow-x-auto">
            {NAV_ITEMS.map((item) => {
              const active = workspace === item.id
              return (
                <button
                  key={item.id}
                  onClick={() => onWorkspaceChange(item.id)}
                  className={cn(
                    'relative h-full inline-flex items-center gap-1.5 px-3 text-[13px] font-medium transition-colors whitespace-nowrap',
                    active ? 'text-zinc-50' : 'text-zinc-400 hover:text-zinc-100',
                  )}
                >
                  <span className={active ? 'text-emerald-400' : 'text-zinc-500'}>{item.icon}</span>
                  {item.label}
                  {active && (
                    <span className="absolute bottom-0 left-2 right-2 h-[2px] bg-emerald-400 rounded-t" />
                  )}
                </button>
              )
            })}
            <Link
              href="/docs"
              className="relative h-full inline-flex items-center gap-1.5 px-3 text-[13px] font-medium text-zinc-400 hover:text-zinc-100 transition-colors whitespace-nowrap"
            >
              <BookOpen className="h-3.5 w-3.5 text-zinc-500" />
              Docs
            </Link>
          </nav>
        </div>

        {/* Right: Clean Equity Readout + Engine Toggle + Mode */}
        <div className="flex items-center gap-3 shrink-0">
          <div className="hidden md:flex items-center gap-4 border-r border-zinc-800 pr-4">
            <div className="text-right leading-tight">
              <div className="text-[10px] uppercase tracking-wider text-zinc-400 font-medium">Equity</div>
              <div className="text-[14px] font-semibold font-mono tabular-nums text-zinc-50">
                {fmtUsd(equity)}
              </div>
            </div>
            <div className="text-right leading-tight hidden lg:block">
              <div className="text-[10px] uppercase tracking-wider text-zinc-400 font-medium">Day P&amp;L</div>
              <div className={cn('text-[13px] font-semibold font-mono tabular-nums', pnlColor(dayPnl))}>
                {dayPnl >= 0 ? '+' : ''}{fmtUsd(dayPnl)} ({dayPnlPct >= 0 ? '+' : ''}{fmtPct(dayPnlPct)})
              </div>
            </div>
          </div>

          <button
            onClick={toggleEngine}
            disabled={engineBusy}
            className={cn(
              'inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-[11px] font-semibold transition-colors',
              engineRunning
                ? 'bg-emerald-500/15 text-emerald-400 border border-emerald-500/35 hover:bg-emerald-500/25'
                : 'bg-emerald-600 text-white hover:bg-emerald-500',
            )}
            title={engineRunning ? 'Click to pause autonomous AI cycles' : 'Click to start autonomous AI cycles'}
          >
            {engineBusy ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : engineRunning ? (
              <Square className="h-2.5 w-2.5 fill-current" />
            ) : (
              <Play className="h-2.5 w-2.5 fill-current" />
            )}
            {engineRunning ? 'Auto Running' : 'Start Auto'}
          </button>

          {killActive ? (
            <button
              onClick={() => runKillSwitch(false)}
              disabled={killBusy}
              title="Click to release Emergency Kill Switch"
              className="inline-flex items-center gap-1.5 rounded border border-rose-500 bg-rose-600 hover:bg-rose-500 px-2.5 py-1 text-[11px] font-bold text-white animate-pulse"
            >
              <OctagonAlert className="h-3.5 w-3.5" />
              HALTED · Release
            </button>
          ) : (
            <AlertDialog>
              <AlertDialogTrigger asChild>
                <button
                  disabled={killBusy}
                  title="Emergency Kill Switch — immediately block all new orders"
                  className="inline-flex items-center gap-1 rounded border border-rose-500/40 bg-rose-500/10 hover:bg-rose-500/20 px-2 py-1 text-[11px] font-semibold text-rose-400 transition-colors"
                >
                  <OctagonAlert className="h-3.5 w-3.5" />
                  <span className="hidden xl:inline">Kill Switch</span>
                </button>
              </AlertDialogTrigger>
              <AlertDialogContent className="bg-zinc-900 border-zinc-800 max-w-md">
                <AlertDialogHeader>
                  <AlertDialogTitle className="text-zinc-100 flex items-center gap-2">
                    <OctagonAlert className="h-4 w-4 text-rose-400" /> Engage Emergency Kill Switch?
                  </AlertDialogTitle>
                  <AlertDialogDescription className="text-zinc-400">
                    Immediately blocks all new automated and manual orders, cancels resting limit orders, and alerts Telegram.
                  </AlertDialogDescription>
                </AlertDialogHeader>
                <AlertDialogFooter className="flex-wrap gap-2">
                  <AlertDialogCancel className="bg-zinc-800 border-zinc-700 text-zinc-200">Cancel</AlertDialogCancel>
                  <AlertDialogAction
                    onClick={() => runKillSwitch(true, false)}
                    className="bg-amber-600 hover:bg-amber-500 text-white"
                  >
                    Halt Only
                  </AlertDialogAction>
                  <AlertDialogAction
                    onClick={() => runKillSwitch(true, true)}
                    className="bg-rose-600 hover:bg-rose-500 text-white"
                  >
                    Halt &amp; Close All
                  </AlertDialogAction>
                </AlertDialogFooter>
              </AlertDialogContent>
            </AlertDialog>
          )}

          <ModeControl />

          <span
            title={connected ? 'Python Core Connected' : 'Python Core Offline'}
            className="hidden sm:inline-flex items-center"
          >
            <LiveDot color={connected ? 'emerald' : 'rose'} pulse={connected} />
          </span>
        </div>
      </div>
    </header>
  )
}
