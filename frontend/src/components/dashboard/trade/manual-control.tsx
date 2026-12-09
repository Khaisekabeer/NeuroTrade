'use client'

import * as React from 'react'
import { Loader2, X, ShieldCheck } from 'lucide-react'
import { useDashboard } from '@/lib/dashboard-store'
import { Panel } from '../layout/panel'
import { fmtPrice, fmtUsd } from '../layout/format'
import { toast } from 'sonner'
import { cn } from '@/lib/utils'

function makeClientOrderId(prefix: string): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `${prefix}-${crypto.randomUUID().slice(0, 12)}`
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
}

export function ManualControl() {
  const activeSymbol = useDashboard((s) => s.activeSymbol)
  const tick = useDashboard((s) => s.ticks[s.activeSymbol])
  const portfolio = useDashboard((s) => s.portfolio)
  const risk = useDashboard((s) => s.risk)
  const status = useDashboard((s) => s.status)
  const [busy, setBusy] = React.useState<string | null>(null)

  const [orderType, setOrderType] = React.useState<'market' | 'limit'>('market')
  const [notionalInput, setNotionalInput] = React.useState<string>('')
  const [limitInput, setLimitInput] = React.useState<string>('')
  const [showBracket, setShowBracket] = React.useState<boolean>(false)
  const [slInput, setSlInput] = React.useState<string>('')
  const [tpInput, setTpInput] = React.useState<string>('')

  const product = risk?.product ?? 'futures'
  const leverage = product === 'futures' ? (risk?.leverage ?? 3) : 1
  const activePos = portfolio?.positions?.find((p) => p.symbol === activeSymbol)
  const hasAnyPos = (portfolio?.positions?.length ?? 0) > 0
  const pendingOrders = portfolio?.pendingOrders ?? []
  const availMargin = portfolio?.availableMargin ?? portfolio?.cash ?? 100000
  const maxBuyingPower = availMargin * leverage
  const refPrice = tick?.price ?? 0
  const feeBps = product === 'futures' ? 6 : 10

  React.useEffect(() => {
    setLimitInput('')
    setSlInput('')
    setTpInput('')
  }, [activeSymbol])

  const parsedNotional = notionalInput.trim() ? Number(notionalInput) : null
  const estPrice = orderType === 'limit' && Number(limitInput) > 0 ? Number(limitInput) : refPrice
  const estQty = parsedNotional && estPrice > 0 ? parsedNotional / estPrice : null
  const estMargin = parsedNotional ? parsedNotional / Math.max(leverage, 1) : null
  const estFee = parsedNotional ? parsedNotional * (feeBps / 10000) : null

  function setSizePct(pct: number) {
    if (pct <= 0) {
      setNotionalInput('')
      return
    }
    const target = Math.floor(maxBuyingPower * pct)
    setNotionalInput(target > 0 ? String(target) : '')
  }

  async function act(action: 'open' | 'close', side?: 'LONG' | 'SHORT') {
    const key = side ? `${action}-${side}` : action
    setBusy(key)
    try {
      const body: Record<string, unknown> = {
        action,
        symbol: activeSymbol,
        clientOrderId: makeClientOrderId(action === 'open' ? (side ?? 'ord') : 'cls'),
      }
      if (action === 'open') {
        body.side = side
        body.orderType = orderType
        if (parsedNotional && parsedNotional > 0) body.notionalUsd = parsedNotional
        if (orderType === 'limit') {
          const lp = Number(limitInput)
          if (!Number.isFinite(lp) || lp <= 0) {
            toast.error('Enter a valid Limit Price')
            setBusy(null)
            return
          }
          body.limitPrice = lp
        }
        if (showBracket && slInput.trim() && Number(slInput) > 0) body.stopLoss = Number(slInput)
        if (showBracket && tpInput.trim() && Number(tpInput) > 0) body.takeProfit = Number(tpInput)
      }

      const res = await fetch('/api/trade', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      const data = await res.json().catch(() => ({}))
      if (action === 'open') {
        if (data?.ok && data?.trade) {
          if (data.trade.status === 'PENDING') {
            toast.success(`Limit ${side} queued for ${activeSymbol}`, {
              description: `Trigger @ ${fmtPrice(data.trade.limitPrice)}`,
            })
          } else {
            const feeTxt = data.trade.feeUsd ? ` · fee $${Number(data.trade.feeUsd).toFixed(2)}` : ''
            toast.success(`Filled ${side} ${activeSymbol}`, {
              description: `${Number(data.trade.size).toFixed(4)} @ ${fmtPrice(data.trade.entryPrice)}${feeTxt}`,
            })
          }
        } else {
          toast.error(`${side} rejected`, { description: data?.error || 'Order validation failed' })
        }
      } else {
        if (data?.ok) {
          toast.success(`Closed ${activeSymbol}`, {
            description: data.trade
              ? `Net P&L ${data.trade.pnl >= 0 ? '+' : ''}${fmtUsd(data.trade.pnl)}`
              : 'No open position',
          })
        } else {
          toast.error('Close failed', { description: data?.error || 'No open position' })
        }
      }
    } catch (e: any) {
      toast.error('Order error', { description: e?.message })
    } finally {
      setBusy(null)
    }
  }

  async function cancelLimit(orderId: string) {
    setBusy(`cancel-${orderId}`)
    try {
      const res = await fetch('/api/trade', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'cancelOrder', orderId }),
      })
      const data = await res.json().catch(() => ({}))
      if (data?.ok) toast.success('Limit order cancelled')
    } finally {
      setBusy(null)
    }
  }

  async function closeAll() {
    setBusy('closeAll')
    try {
      const res = await fetch('/api/trade', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'closeAll' }),
      })
      const data = await res.json().catch(() => ({}))
      if (data?.ok) toast.success(`Closed ${data.closed} position(s)`)
      else toast.error('Close all failed', { description: data?.error })
    } finally {
      setBusy(null)
    }
  }

  return (
    <Panel
      title="Order"
      subtitle={activeSymbol || 'BTC/USDT'}
      actions={
        <span
          title="ACID atomic settlement (SQLite WAL + idempotency + margin & bracket checks)"
          className="inline-flex items-center gap-1 rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-mono font-semibold text-emerald-300"
        >
          <ShieldCheck className="h-3 w-3" />
          {status?.mode === 'live' ? 'LIVE' : 'ACID'}
        </span>
      }
      bodyClassName="p-3 space-y-3"
    >
      {/* Market | Limit + Compact Margin Readout */}
      <div className="flex items-center justify-between gap-2">
        <div className="inline-flex rounded border border-zinc-800 bg-zinc-950 p-0.5">
          {(['market', 'limit'] as const).map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => {
                setOrderType(t)
                if (t === 'limit' && !limitInput && refPrice > 0) {
                  setLimitInput(refPrice.toFixed(refPrice > 100 ? 2 : 4))
                }
              }}
              className={cn(
                'px-2.5 py-1 rounded text-xs font-semibold capitalize transition-colors',
                orderType === t ? 'bg-zinc-800 text-zinc-50' : 'text-zinc-400 hover:text-zinc-200',
              )}
            >
              {t}
            </button>
          ))}
        </div>
        <div className="text-right font-mono text-[11px] text-zinc-400">
          <span>{product === 'futures' ? `${leverage}x` : 'Spot'}</span>
          <span className="mx-1.5 text-zinc-700">·</span>
          <span className="text-zinc-200">{fmtUsd(availMargin, 0)}</span>
        </div>
      </div>

      {/* Live Bid / Ask */}
      {tick && (
        <div className="grid grid-cols-2 gap-2 rounded border border-zinc-800/80 bg-zinc-950/70 px-2.5 py-1.5 font-mono text-xs tabular-nums">
          <div>
            <span className="text-[10px] text-zinc-500 block">Bid</span>
            <span className="text-emerald-400 font-semibold">{fmtPrice(tick.bid)}</span>
          </div>
          <div className="text-right">
            <span className="text-[10px] text-zinc-500 block">Ask</span>
            <span className="text-rose-400 font-semibold">{fmtPrice(tick.ask)}</span>
          </div>
        </div>
      )}

      {/* Limit Price (shown only in Limit mode) */}
      {orderType === 'limit' && (
        <div className="space-y-1">
          <label className="text-[11px] text-zinc-400 font-medium">Limit Price (USD)</label>
          <input
            type="number"
            step="any"
            value={limitInput}
            onChange={(e) => setLimitInput(e.target.value)}
            placeholder={refPrice > 0 ? refPrice.toFixed(2) : 'Price'}
            className="w-full rounded border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs font-mono text-zinc-100 focus:outline-none focus:border-zinc-600"
          />
        </div>
      )}

      {/* Order Size */}
      <div className="space-y-1.5">
        <div className="flex items-center justify-between text-[11px]">
          <span className="text-zinc-400 font-medium">Amount (USD)</span>
          <div className="flex items-center gap-1">
            {[
              { label: 'Auto', pct: 0 },
              { label: '10%', pct: 0.1 },
              { label: '25%', pct: 0.25 },
              { label: '50%', pct: 0.5 },
            ].map((p) => (
              <button
                key={p.label}
                type="button"
                onClick={() => setSizePct(p.pct)}
                className="rounded border border-zinc-800 bg-zinc-950 hover:bg-zinc-800 px-1.5 py-0.5 text-[10px] font-mono text-zinc-300"
              >
                {p.label}
              </button>
            ))}
          </div>
        </div>
        <input
          type="number"
          min="10"
          step="any"
          value={notionalInput}
          onChange={(e) => setNotionalInput(e.target.value)}
          placeholder="Auto risk sizing"
          className="w-full rounded border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs font-mono text-zinc-100 placeholder:text-zinc-500 focus:outline-none focus:border-zinc-600"
        />
        {parsedNotional && parsedNotional > 0 && (
          <div className="flex items-center justify-between text-[11px] font-mono text-zinc-400">
            <span>{estQty ? `${estQty.toFixed(4)} ${activeSymbol.split('/')[0]}` : '—'}</span>
            <span>Margin {estMargin ? fmtUsd(estMargin, 0) : '—'}</span>
            <span>Fee ~{estFee ? `$${estFee.toFixed(2)}` : '—'}</span>
          </div>
        )}
      </div>

      {/* Progressive-Disclosure TP / SL Checkbox */}
      <div className="space-y-2">
        <label className="inline-flex items-center gap-2 text-xs text-zinc-300 cursor-pointer select-none">
          <input
            type="checkbox"
            checked={showBracket}
            onChange={(e) => setShowBracket(e.target.checked)}
            className="rounded border-zinc-700 bg-zinc-950 accent-emerald-500"
          />
          <span>Custom TP / SL</span>
          <span className="text-[11px] text-zinc-500">(default: auto ATR)</span>
        </label>
        {showBracket && (
          <div className="grid grid-cols-2 gap-2">
            <input
              type="number"
              step="any"
              value={slInput}
              onChange={(e) => setSlInput(e.target.value)}
              placeholder="Stop Loss ($)"
              className="w-full rounded border border-zinc-800 bg-zinc-950 px-2 py-1.5 text-xs font-mono text-rose-300 placeholder:text-zinc-500 focus:outline-none focus:border-zinc-600"
            />
            <input
              type="number"
              step="any"
              value={tpInput}
              onChange={(e) => setTpInput(e.target.value)}
              placeholder="Take Profit ($)"
              className="w-full rounded border border-zinc-800 bg-zinc-950 px-2 py-1.5 text-xs font-mono text-emerald-300 placeholder:text-zinc-500 focus:outline-none focus:border-zinc-600"
            />
          </div>
        )}
      </div>

      {/* Primary Buy / Sell Buttons */}
      <div className="grid grid-cols-2 gap-2">
        <button
          onClick={() => act('open', 'LONG')}
          disabled={!!busy}
          className="h-9 rounded bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-xs font-bold text-white transition-colors inline-flex items-center justify-center gap-1.5"
        >
          {busy === 'open-LONG' && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          Buy / Long
        </button>
        <button
          onClick={() => act('open', 'SHORT')}
          disabled={!!busy || product === 'spot'}
          title={product === 'spot' ? 'Switch to Futures in Settings to Short' : undefined}
          className="h-9 rounded bg-rose-600 hover:bg-rose-500 disabled:opacity-40 text-xs font-bold text-white transition-colors inline-flex items-center justify-center gap-1.5"
        >
          {busy === 'open-SHORT' && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          Sell / Short
        </button>
      </div>

      {/* Close / Flatten shown only when positions are actually open */}
      {hasAnyPos && (
        <div className="grid grid-cols-2 gap-2">
          <button
            onClick={() => act('close')}
            disabled={!!busy || !activePos}
            className="h-8 rounded border border-zinc-800 bg-zinc-950 hover:bg-zinc-800 disabled:opacity-40 text-xs font-medium text-zinc-200 inline-flex items-center justify-center gap-1"
          >
            {busy === 'close' ? <Loader2 className="h-3 w-3 animate-spin" /> : <X className="h-3 w-3" />}
            Close {activeSymbol?.split('/')[0]}
          </button>
          <button
            onClick={closeAll}
            disabled={!!busy}
            className="h-8 rounded border border-zinc-800 bg-zinc-950 hover:border-rose-500/50 hover:text-rose-400 text-xs font-medium text-zinc-400 inline-flex items-center justify-center gap-1"
          >
            {busy === 'closeAll' && <Loader2 className="h-3 w-3 animate-spin" />}
            Flatten All
          </button>
        </div>
      )}

      {/* Resting Limit Orders (only when present) */}
      {pendingOrders.length > 0 && (
        <div className="pt-2 border-t border-zinc-800 space-y-1">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
            Open Limits ({pendingOrders.length})
          </div>
          {pendingOrders.map((o) => (
            <div
              key={o.id}
              className="flex items-center justify-between gap-2 rounded border border-zinc-800 bg-zinc-950 px-2 py-1 text-[11px] font-mono"
            >
              <span className={o.side === 'LONG' ? 'text-emerald-400' : 'text-rose-400'}>
                {o.side} {o.symbol.split('/')[0]} @ {fmtPrice(o.limitPrice)}
              </span>
              <button
                onClick={() => cancelLimit(o.id)}
                disabled={busy === `cancel-${o.id}`}
                className="text-zinc-400 hover:text-rose-400"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      )}
    </Panel>
  )
}
