'use client'

import * as React from 'react'
import { Wallet, X, Pencil, Check } from 'lucide-react'
import { useDashboard } from '@/lib/dashboard-store'
import { Panel } from '../layout/panel'
import { fmtPrice, fmtUsd, pnlColor } from '../layout/format'
import { toast } from 'sonner'
import { cn } from '@/lib/utils'
import type { Position } from '@/lib/types'

export function PositionsTable() {
  const portfolio = useDashboard((s) => s.portfolio)
  const ticks = useDashboard((s) => s.ticks)
  const [closing, setClosing] = React.useState<string | null>(null)
  const [editing, setEditing] = React.useState<string | null>(null)
  const [editSl, setEditSl] = React.useState<string>('')
  const [editTp, setEditTp] = React.useState<string>('')
  const [saving, setSaving] = React.useState(false)

  const positions: Position[] = portfolio?.positions ?? []

  async function closePosition(symbol: string) {
    setClosing(symbol)
    try {
      const res = await fetch('/api/trade', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'close', symbol }),
      })
      const data = await res.json().catch(() => ({}))
      if (data?.ok) {
        toast.success(`Closed ${symbol}`, {
          description: data.trade
            ? `Net P&L ${data.trade.pnl >= 0 ? '+' : ''}$${Number(data.trade.pnl).toFixed(2)}`
            : undefined,
        })
      } else {
        toast.error(`Failed to close ${symbol}`, { description: data?.error ?? 'No open position' })
      }
    } catch (e: any) {
      toast.error('Close failed', { description: e?.message })
    } finally {
      setClosing(null)
    }
  }

  function startEdit(p: Position) {
    setEditing(p.symbol)
    setEditSl(p.stopLoss > 0 ? p.stopLoss.toFixed(p.entryPrice > 100 ? 2 : 4) : '')
    setEditTp(p.takeProfit > 0 ? p.takeProfit.toFixed(p.entryPrice > 100 ? 2 : 4) : '')
  }

  async function saveBracket(symbol: string) {
    setSaving(true)
    try {
      const res = await fetch('/api/trade', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action: 'modify',
          symbol,
          stopLoss: editSl.trim() ? Number(editSl) : 0,
          takeProfit: editTp.trim() ? Number(editTp) : 0,
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (data?.ok) {
        toast.success(`Updated ${symbol} SL/TP atomically`)
        setEditing(null)
      } else {
        toast.error('Modify rejected', { description: data?.error || 'Invalid SL/TP bracket' })
      }
    } catch (e: any) {
      toast.error('Modify error', { description: e?.message })
    } finally {
      setSaving(false)
    }
  }

  return (
    <Panel
      title="Open Positions"
      subtitle={`${positions.length} active`}
      icon={<Wallet className="h-4 w-4" />}
      bodyClassName="p-0"
    >
      {positions.length === 0 ? (
        <div className="grid place-items-center h-36 text-xs text-zinc-400 px-4 text-center">
          <div>
            <Wallet className="h-5 w-5 mx-auto mb-1.5 text-zinc-500" />
            No open positions — agents are scanning or place a manual order from the Order Ticket
          </div>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="bg-zinc-900/70 text-zinc-400 border-b border-zinc-800">
              <tr>
                <th className="text-left font-medium px-3.5 py-2.5">Symbol</th>
                <th className="text-left font-medium px-2 py-2.5">Side</th>
                <th className="text-right font-medium px-2 py-2.5">Size</th>
                <th className="text-right font-medium px-2 py-2.5">Entry</th>
                <th className="text-right font-medium px-2 py-2.5">Current</th>
                <th className="text-right font-medium px-2 py-2.5">Unrealized</th>
                <th className="text-right font-medium px-2 py-2.5">Stop Loss</th>
                <th className="text-right font-medium px-2 py-2.5">Take Profit</th>
                <th className="text-right font-medium px-3.5 py-2.5">Action</th>
              </tr>
            </thead>
            <tbody>
              {positions.map((p) => {
                const tick = ticks[p.symbol]
                const current = tick?.price ?? p.entryPrice
                const upnl = p.unrealized
                const sideLong = p.side === 'LONG'
                const isEditing = editing === p.symbol

                return (
                  <tr key={p.symbol} className="border-b border-zinc-800/60 hover:bg-zinc-800/35">
                    <td className="px-3.5 py-2.5 font-semibold text-zinc-100">{p.symbol}</td>
                    <td className="px-2 py-2.5">
                      <span
                        className={cn(
                          'rounded border px-1.5 py-0.5 text-[11px] font-bold',
                          sideLong
                            ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40'
                            : 'bg-rose-500/15 text-rose-300 border-rose-500/40',
                        )}
                      >
                        {p.side}
                      </span>
                    </td>
                    <td className="px-2 py-2.5 text-right font-mono tabular-nums text-zinc-200">{p.size.toFixed(4)}</td>
                    <td className="px-2 py-2.5 text-right font-mono tabular-nums text-zinc-200">{fmtPrice(p.entryPrice)}</td>
                    <td className="px-2 py-2.5 text-right font-mono tabular-nums text-zinc-100 font-medium">{fmtPrice(current)}</td>
                    <td className={cn('px-2 py-2.5 text-right font-mono tabular-nums font-semibold', pnlColor(upnl))}>
                      {upnl >= 0 ? '+' : ''}{fmtUsd(upnl)}
                    </td>
                    <td className="px-2 py-2.5 text-right font-mono tabular-nums text-rose-300">
                      {isEditing ? (
                        <input
                          type="number"
                          step="any"
                          value={editSl}
                          onChange={(e) => setEditSl(e.target.value)}
                          className="w-24 rounded border border-zinc-700 bg-zinc-950 px-1.5 py-0.5 text-right text-xs text-rose-300 focus:outline-none"
                        />
                      ) : (
                        fmtPrice(p.stopLoss)
                      )}
                    </td>
                    <td className="px-2 py-2.5 text-right font-mono tabular-nums text-emerald-300">
                      {isEditing ? (
                        <input
                          type="number"
                          step="any"
                          value={editTp}
                          onChange={(e) => setEditTp(e.target.value)}
                          className="w-24 rounded border border-zinc-700 bg-zinc-950 px-1.5 py-0.5 text-right text-xs text-emerald-300 focus:outline-none"
                        />
                      ) : (
                        fmtPrice(p.takeProfit)
                      )}
                    </td>
                    <td className="px-3.5 py-2.5 text-right">
                      <div className="inline-flex items-center gap-1.5">
                        {isEditing ? (
                          <>
                            <button
                              onClick={() => saveBracket(p.symbol)}
                              disabled={saving}
                              className="inline-flex items-center gap-1 rounded border border-emerald-500/40 bg-emerald-500/15 px-2 py-1 text-[11px] font-semibold text-emerald-300 hover:bg-emerald-500/25 disabled:opacity-50"
                            >
                              <Check className="h-3 w-3" /> Save
                            </button>
                            <button
                              onClick={() => setEditing(null)}
                              className="rounded border border-zinc-700 bg-zinc-800 px-1.5 py-1 text-[11px] text-zinc-300 hover:bg-zinc-700"
                            >
                              Cancel
                            </button>
                          </>
                        ) : (
                          <>
                            <button
                              onClick={() => startEdit(p)}
                              title="Modify Stop-Loss / Take-Profit"
                              className="inline-flex items-center gap-1 rounded border border-zinc-700 bg-zinc-900 hover:bg-zinc-800 px-2 py-1 text-[11px] font-medium text-zinc-300 transition-colors"
                            >
                              <Pencil className="h-3 w-3" /> SL/TP
                            </button>
                            <button
                              onClick={() => closePosition(p.symbol)}
                              disabled={closing === p.symbol}
                              className="inline-flex items-center gap-1 rounded border border-rose-500/40 bg-rose-500/10 px-2 py-1 text-[11px] font-semibold text-rose-300 hover:bg-rose-500/20 disabled:opacity-50 transition-colors"
                            >
                              <X className="h-3 w-3" />
                              {closing === p.symbol ? '…' : 'Close'}
                            </button>
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  )
}
