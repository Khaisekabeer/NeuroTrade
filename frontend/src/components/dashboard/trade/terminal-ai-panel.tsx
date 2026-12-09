'use client'

import * as React from 'react'
import { Wrench } from 'lucide-react'
import { toast } from 'sonner'
import { useDashboard } from '@/lib/dashboard-store'
import { Panel } from '../layout/panel'
import { fmtPct, signalBg, timeAgo } from '../layout/format'
import { cn } from '@/lib/utils'

const SPECIALISTS: { key: string; label: string }[] = [
  { key: 'ml', label: 'ML' },
  { key: 'technical', label: 'Tech' },
  { key: 'sentiment', label: 'News' },
  { key: 'risk', label: 'Risk' },
]

export function TerminalAIPanel() {
  const activeSymbol = useDashboard((s) => s.activeSymbol)
  const decisions = useDashboard((s) => s.decisions)
  const ml = useDashboard((s) => s.mlBySymbol[s.activeSymbol])
  const status = useDashboard((s) => s.status)
  const setStatus = useDashboard((s) => s.setStatus)
  const [updatingMode, setUpdatingMode] = React.useState(false)

  const decision = React.useMemo(
    () => decisions.find((d) => d.symbol === activeSymbol) ?? null,
    [decisions, activeSymbol],
  )

  const llmStats = status?.llmStats
  const activeCostMode = llmStats?.costMode ?? 'eco'
  const agentsMap = (decision?.agents ?? {}) as Record<string, any>
  const probUp = ml?.probUp ?? 0.5

  const switchCostMode = async (mode: 'local_only' | 'eco' | 'full') => {
    if (updatingMode || mode === activeCostMode) return
    setUpdatingMode(true)
    try {
      const res = await fetch('/api/llm-config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ costMode: mode }),
      })
      const json = await res.json()
      if (res.ok && json.ok) {
        if (status) setStatus({ ...status, llmStats: json })
        toast.success(
          mode === 'local_only'
            ? '$0 Local Mode active (zero cloud API spend)'
            : mode === 'eco'
              ? 'Eco Token Guard active (~95% fewer tokens)'
              : 'Full LLM Mode active',
        )
      }
    } catch {
      toast.error('Failed to update AI mode')
    } finally {
      setUpdatingMode(false)
    }
  }

  return (
    <Panel
      title="AI Signal"
      subtitle={decision ? `Cycle #${decision.cycle}` : 'Scanning'}
      actions={
        decision ? (
          <span className="text-[11px] font-mono text-zinc-400">{timeAgo(decision.ts)}</span>
        ) : null
      }
      bodyClassName="p-3 space-y-2.5"
    >
      {/* Clean Decision Summary */}
      <div className="rounded border border-zinc-800 bg-zinc-950/80 p-2.5 space-y-2">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <span
              className={cn(
                'rounded border px-2 py-0.5 text-xs font-bold tracking-wide',
                signalBg(decision?.signal ?? 'FLAT'),
              )}
            >
              {decision?.signal ?? 'WAIT'}
            </span>
            <span className="text-xs font-mono tabular-nums text-zinc-100 font-semibold">
              {decision ? fmtPct(decision.confidence, 0) : '—'}
            </span>
          </div>
          <span className="text-[11px] font-mono text-zinc-400">
            P(up){' '}
            <span className={probUp >= 0.5 ? 'text-emerald-400 font-semibold' : 'text-rose-400 font-semibold'}>
              {fmtPct(probUp, 1)}
            </span>
          </span>
        </div>

        <p className="text-xs text-zinc-300 leading-relaxed line-clamp-2" title={decision?.rationale ?? ''}>
          {decision?.rationale ?? 'Scanning live market signals…'}
        </p>

        {decision?.toolTrace && decision.toolTrace.length > 0 && (
          <div className="flex flex-wrap items-center gap-1 pt-1 border-t border-zinc-800/80">
            <Wrench className="h-3 w-3 text-emerald-400 shrink-0" />
            {decision.toolTrace.map((t, i) => (
              <span
                key={`${t.tool}-${i}`}
                title={`${t.tool} (${t.durationMs}ms): ${t.summary}`}
                className="rounded border border-emerald-500/25 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-mono text-emerald-300"
              >
                {t.tool.replace('check_', '').replace('get_', '').replace('inspect_', '')}
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Compact 2x2 Specialist Glance Grid */}
      <div className="grid grid-cols-2 gap-1.5">
        {SPECIALISTS.map(({ key, label }) => {
          const a = agentsMap[key]
          const sig = a?.signal ?? '—'
          const conf = typeof a?.confidence === 'number' ? fmtPct(a.confidence, 0) : '—'
          return (
            <div
              key={key}
              title={a?.rationale ?? ''}
              className="flex items-center justify-between rounded border border-zinc-800/80 bg-zinc-950/70 px-2.5 py-1.5 text-xs"
            >
              <span className="text-zinc-300 font-medium">{label}</span>
              <span className={cn('rounded border px-1.5 py-0.5 text-[10px] font-bold', signalBg(sig))}>
                {sig} <span className="font-mono font-normal opacity-80">{conf}</span>
              </span>
            </div>
          )
        })}
      </div>

      {/* 1-Line AI Token Guard */}
      <div className="flex items-center justify-between gap-2 pt-1 border-t border-zinc-800/80 text-[11px]">
        <div className="inline-flex rounded border border-zinc-800 bg-zinc-950 p-0.5">
          {(
            [
              { id: 'local_only', label: '$0 Local' },
              { id: 'eco', label: 'Eco' },
              { id: 'full', label: 'Full' },
            ] as const
          ).map((opt) => (
            <button
              key={opt.id}
              disabled={updatingMode}
              onClick={() => switchCostMode(opt.id)}
              className={cn(
                'px-2 py-0.5 rounded text-[10px] font-semibold transition-colors',
                activeCostMode === opt.id
                  ? opt.id === 'full'
                    ? 'bg-zinc-700 text-zinc-100'
                    : 'bg-emerald-500/20 text-emerald-300'
                  : 'text-zinc-500 hover:text-zinc-300',
              )}
            >
              {opt.label}
            </button>
          ))}
        </div>
        <span className="font-mono text-[11px] text-zinc-400">
          {llmStats && llmStats.dailyCallBudget > 0
            ? `${llmStats.cloudCallsToday}/${llmStats.dailyCallBudget} cloud`
            : `${llmStats?.cloudCallsToday ?? 0} cloud · ${llmStats?.ollamaCallsToday ?? 0} ollama`}
        </span>
      </div>
    </Panel>
  )
}
