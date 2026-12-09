'use client'

import * as React from 'react'
import { cn } from '@/lib/utils'

// Clean monochrome zinc panel surface — crisp 1px hairlines, zero clutter.
export interface PanelProps extends Omit<React.HTMLAttributes<HTMLDivElement>, 'title'> {
  title?: React.ReactNode
  subtitle?: React.ReactNode
  icon?: React.ReactNode
  actions?: React.ReactNode
  bodyClassName?: string
  noPad?: boolean
}

export function Panel({
  title,
  subtitle,
  icon,
  actions,
  bodyClassName,
  noPad,
  className,
  children,
  ...rest
}: PanelProps) {
  return (
    <section
      className={cn(
        'relative flex flex-col rounded-lg border border-zinc-800/90 bg-zinc-900/80 overflow-hidden',
        className,
      )}
      {...rest}
    >
      {(title || actions) && (
        <header className="flex items-center justify-between gap-3 border-b border-zinc-800/90 px-3.5 py-2.5 bg-zinc-900">
          <div className="flex items-center gap-2 min-w-0">
            {icon && <span className="text-zinc-400 shrink-0">{icon}</span>}
            <div className="min-w-0 flex items-baseline gap-2.5">
              {title && (
                <h3 className="text-[13px] font-semibold tracking-tight text-zinc-100 truncate">
                  {title}
                </h3>
              )}
              {subtitle && (
                <span className="text-[12px] text-zinc-400 truncate hidden sm:inline">{subtitle}</span>
              )}
            </div>
          </div>
          {actions && <div className="shrink-0">{actions}</div>}
        </header>
      )}
      <div className={cn(noPad ? '' : 'p-3.5', 'flex-1 min-w-0', bodyClassName)}>
        {children}
      </div>
    </section>
  )
}

export function StatTile({
  label,
  value,
  hint,
  valueClassName,
}: {
  label: React.ReactNode
  value: React.ReactNode
  hint?: React.ReactNode
  valueClassName?: string
}) {
  return (
    <div className="rounded-md border border-zinc-800/80 bg-zinc-950/70 px-3 py-2">
      <div className="text-[10px] font-medium uppercase tracking-wider text-zinc-500">{label}</div>
      <div className={cn('text-sm font-semibold tabular-nums text-zinc-100 mt-0.5', valueClassName)}>
        {value}
      </div>
      {hint && <div className="text-[10px] text-zinc-500 mt-0.5">{hint}</div>}
    </div>
  )
}

export function LiveDot({
  color = 'emerald',
  pulse = true,
  className,
}: {
  color?: 'emerald' | 'rose' | 'amber' | 'zinc' | 'sky'
  pulse?: boolean
  className?: string
}) {
  const colorMap: Record<string, string> = {
    emerald: 'bg-emerald-500',
    rose: 'bg-rose-500',
    amber: 'bg-amber-400',
    zinc: 'bg-zinc-500',
    sky: 'bg-emerald-400',
  }
  return (
    <span className={cn('relative inline-flex h-1.5 w-1.5', className)}>
      {pulse && (
        <span
          className={cn(
            'absolute inline-flex h-full w-full animate-ping rounded-full opacity-60',
            colorMap[color],
          )}
        />
      )}
      <span className={cn('relative inline-flex h-1.5 w-1.5 rounded-full', colorMap[color])} />
    </span>
  )
}
