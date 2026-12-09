'use client'

import * as React from 'react'
import { Terminal, Wrench } from 'lucide-react'
import { useDashboard } from '@/lib/dashboard-store'
import { Panel, LiveDot } from '../layout/panel'
import { fmtTime } from '../layout/format'
import { cn } from '@/lib/utils'

function fmtArgs(args: Record<string, unknown> | undefined): string {
  if (!args) return ''
  const entries = Object.entries(args).filter(([, v]) => v !== undefined && v !== null && v !== '')
  if (!entries.length) return ''
  return entries.map(([k, v]) => `${k}=${String(v)}`).join(', ')
}

export function DeliberationLog() {
  const decisions = useDashboard((s) => s.decisions)

  const lines = React.useMemo(() => {
    const out: { ts: number; line: React.ReactNode; key: string }[] = []
    for (const d of decisions) {
      const tools = d.toolTrace ?? []
      out.push({
        ts: d.ts,
        key: `${d.cycle}-${d.symbol}-orch`,
        line: (
          <div className="leading-relaxed">
            <span className="text-emerald-400 font-semibold">[ORCH #{d.cycle}]</span>{' '}
            <span className="text-zinc-200 font-semibold">{d.symbol}</span>{' '}
            <span
              className={cn(
                'inline-block rounded px-1.5 py-0.5 text-[11px] font-bold tracking-wide',
                d.signal === 'LONG'
                  ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
                  : d.signal === 'SHORT'
                    ? 'bg-rose-500/15 text-rose-300 border border-rose-500/30'
                    : 'bg-zinc-800 text-zinc-300 border border-zinc-700',
              )}
            >
              {d.signal}
            </span>{' '}
            <span className="text-zinc-400">conf {(d.confidence * 100).toFixed(0)}%</span>{' '}
            {tools.length > 0 && (
              <span className="inline-flex items-center gap-1 rounded bg-emerald-500/10 border border-emerald-500/25 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300 mr-1">
                <Wrench className="h-2.5 w-2.5" /> {tools.length} tool{tools.length > 1 ? 's' : ''}
              </span>
            )}
            <span className="text-zinc-200">{d.rationale}</span>
          </div>
        ),
      })

      // Render real Tool-Calling trace right below the Orchestrator decision
      for (let i = 0; i < tools.length; i++) {
        const t = tools[i]
        const argStr = fmtArgs(t.args)
        out.push({
          ts: d.ts,
          key: `${d.cycle}-${d.symbol}-tool-${i}-${t.tool}`,
          line: (
            <div className="leading-relaxed pl-3 border-l-2 border-emerald-500/40 ml-2 flex flex-wrap items-baseline gap-x-1.5">
              <span
                className={cn(
                  'rounded px-1 py-0.5 text-[10px] font-bold tracking-wider uppercase',
                  t.ok
                    ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
                    : 'bg-rose-500/15 text-rose-300 border border-rose-500/30',
                )}
              >
                TOOL
              </span>
              <span className="text-zinc-100 font-semibold">
                {t.tool}
                {argStr ? <span className="text-zinc-400 font-normal">({argStr})</span> : '()'}
              </span>
              <span className="text-zinc-500">→</span>
              <span className="text-zinc-300">{t.summary}</span>
              <span className="text-[11px] text-zinc-500 ml-auto">
                {t.caller} · {t.durationMs}ms
              </span>
            </div>
          ),
        })
      }

      for (const [agentName, a] of Object.entries(d.agents || {})) {
        out.push({
          ts: (a as any).ts || d.ts,
          key: `${d.cycle}-${d.symbol}-${agentName}`,
          line: (
            <div className="leading-relaxed pl-3 border-l border-zinc-800 ml-2">
              <span className="text-zinc-500">└</span>{' '}
              <span className="text-zinc-200 font-semibold">{agentName.toUpperCase()}</span>{' '}
              <span
                className={cn(
                  'font-bold',
                  a.signal === 'LONG' ? 'text-emerald-400' : a.signal === 'SHORT' ? 'text-rose-400' : 'text-zinc-400',
                )}
              >
                {a.signal}
              </span>{' '}
              <span className="text-zinc-400">({(a.confidence * 100).toFixed(0)}%)</span>{' '}
              <span className="text-zinc-300">{a.rationale}</span>
            </div>
          ),
        })
      }
    }
    return out
  }, [decisions])

  return (
    <Panel
      title="Agent Deliberation & Tool Trace"
      subtitle={`${decisions.length} cycles · newest first`}
      icon={<Terminal className="h-4 w-4" />}
      actions={
        <span className="flex items-center gap-1.5 text-[11px] text-zinc-400">
          <LiveDot color="emerald" pulse /> live stream
        </span>
      }
      bodyClassName="p-0"
    >
      <div className="max-h-96 overflow-y-auto [&::-webkit-scrollbar]:w-1.5 [&::-webkit-scrollbar-thumb]:rounded-full [&::-webkit-scrollbar-thumb]:bg-zinc-700 [&::-webkit-scrollbar-track]:bg-transparent bg-zinc-950/90 font-mono text-[12px]">
        {lines.length === 0 ? (
          <div className="grid place-items-center h-36 text-xs text-zinc-400">
            <div className="text-center">
              <Terminal className="h-4 w-4 mx-auto mb-1.5 opacity-60" />
              Awaiting orchestrator decisions &amp; tool calls…
            </div>
          </div>
        ) : (
          <ul className="divide-y divide-zinc-900/90">
            {lines.map((l) => (
              <li key={l.key} className="px-3.5 py-2 hover:bg-zinc-900/60 transition-colors">
                <div className="flex gap-3">
                  <span className="text-zinc-500 shrink-0 tabular-nums">{fmtTime(l.ts)}</span>
                  <div className="min-w-0 flex-1">{l.line}</div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </Panel>
  )
}
