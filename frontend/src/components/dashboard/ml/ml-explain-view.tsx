'use client'

import * as React from 'react'
import { RefreshCw, Loader2, BarChart3, Layers, Database, Play, CheckCircle2, AlertTriangle } from 'lucide-react'
import { useDashboard } from '@/lib/dashboard-store'
import { Panel } from '../layout/panel'
import { AgentRoster } from './agent-roster'
import { toast } from 'sonner'
import { cn } from '@/lib/utils'

interface TimeframeRow {
  timeframe: string
  trained: boolean
  active: boolean
  modelsLoaded: { xgb: boolean; lstm: boolean }
  trainedAt?: string | null
  trainBars: number
  valBars: number
  xgbValAcc?: number | null
  xgbValAuc?: number | null
  lstmMaeBps?: number | null
  ensembleValAcc?: number | null
  highConfAcc?: number | null
}

interface SeriesHealth {
  symbol: string
  timeframe: string
  bars: number
  ageSeconds: number
  isFresh: boolean
  missingBars: number
}

interface MLMeta {
  activeTimeframe: string
  modelsLoaded: { xgb: boolean; lstm: boolean }
  featureCols: string[]
  seqLen: number
  metadata: {
    trained_at?: string
    timeframe?: string
    train_bars?: number
    val_bars?: number
    xgb?: {
      val_accuracy?: number
      val_auc?: number
      val_logloss?: number
      feature_importance?: Record<string, number>
    }
    lstm?: {
      best_epoch?: number
      val_dir_accuracy?: number
      val_mae_bps?: number
    }
    ensemble?: {
      val_accuracy?: number
      val_auc?: number
      high_conf_accuracy?: number | null
    }
  }
  timeframeMatrix: TimeframeRow[]
  timeseries: SeriesHealth[]
  trainingJob?: { running: boolean; timeframe?: string | null; status?: string; error?: string | null }
}

const FEATURE_HELP: Record<string, string> = {
  return_1: '1-bar return',
  return_3: '3-bar return',
  return_6: '6-bar return',
  rsi: 'RSI(14)',
  macd_hist: 'MACD / close',
  ema_cross: 'EMA12-26 / EMA26',
  boll_pct_b: 'Bollinger %B',
  atr_pct: 'ATR(14) / close',
  vol_norm: '50-bar vol z-score',
}

export function MLExplainView() {
  const activeSymbol = useDashboard((s) => s.activeSymbol)
  const ml = useDashboard((s) => s.mlBySymbol[s.activeSymbol])
  const setStatus = useDashboard((s) => s.setStatus)
  const [meta, setMeta] = React.useState<MLMeta | null>(null)
  const [reloading, setReloading] = React.useState(false)
  const [startingTrain, setStartingTrain] = React.useState<string | null>(null)

  const fetchMeta = React.useCallback(async () => {
    try {
      const res = await fetch('/api/ml-meta', { cache: 'no-store' })
      setMeta(await res.json())
    } catch {
      // ignore
    }
  }, [])

  React.useEffect(() => {
    fetchMeta()
    const iv = setInterval(fetchMeta, 5000)
    return () => clearInterval(iv)
  }, [fetchMeta])

  async function reloadModels() {
    setReloading(true)
    try {
      const res = await fetch('/api/ml-meta', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({}) })
      const data = await res.json()
      if (data?.ok) {
        toast.success('Reloaded all multi-timeframe weights from disk')
        fetchMeta()
      }
    } finally {
      setReloading(false)
    }
  }

  async function triggerTrain(tf: string) {
    setStartingTrain(tf)
    try {
      const res = await fetch('/api/ml-meta', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'train', timeframe: tf, bars: 2500, epochs: 45 }),
      })
      const data = await res.json()
      if (data?.ok) {
        toast.success(`Started background training for ${tf}`, {
          description: 'XGBoost + LSTM will auto-reload as soon as training finishes.',
        })
        fetchMeta()
      } else {
        toast.error('Cannot start training', { description: data?.error || 'Busy' })
      }
    } finally {
      setStartingTrain(null)
    }
  }

  async function switchTf(tf: string) {
    const res = await fetch('/api/timeframe', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ timeframe: tf }),
    })
    const data = await res.json()
    if (data?.ok) {
      const sres = await fetch('/api/status', { cache: 'no-store' })
      setStatus(await sres.json())
      toast.success(`Switched live timeframe → ${tf}`)
      fetchMeta()
    }
  }

  const shapEntries = Object.entries(ml?.explain?.xgbShap || {}).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
  const maxShap = shapEntries.length ? Math.max(...shapEntries.map(([, v]) => Math.abs(v)), 0.01) : 1
  const lstmAttr = Object.entries(ml?.explain?.lstmLayers?.featureAttribution || {}).sort((a, b) => b[1] - a[1])
  const temporal = ml?.explain?.lstmLayers?.temporalFocus
  const job = meta?.trainingJob

  return (
    <div className="space-y-3">
      {/* Multi-Timeframe Model Registry Matrix */}
      <Panel
        title="Multi-Timeframe ML Model Registry"
        subtitle={`Active: ${meta?.activeTimeframe ?? '5m'} · Dedicated XGBoost + LSTM per timeframe`}
        icon={<Layers className="h-4 w-4" />}
        actions={
          <div className="flex items-center gap-2">
            <button
              onClick={() => triggerTrain('all')}
              disabled={job?.running || startingTrain !== null}
              className="inline-flex items-center gap-1 rounded bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 px-2.5 py-1 text-[11px] font-semibold text-white"
            >
              {job?.running ? <Loader2 className="h-3 w-3 animate-spin" /> : <Play className="h-3 w-3" />}
              Train All TFs
            </button>
            <button
              onClick={reloadModels}
              disabled={reloading}
              className="inline-flex items-center gap-1 rounded border border-zinc-700 bg-zinc-800 px-2 py-1 text-[11px] text-zinc-200 hover:bg-zinc-700"
            >
              {reloading ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
              Reload
            </button>
          </div>
        }
        bodyClassName="p-0"
      >
        {job?.running && (
          <div className="px-3.5 py-2 border-b border-zinc-800 bg-emerald-500/10 text-xs text-emerald-300 flex items-center gap-2">
            <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" />
            <span>{job.status}</span>
          </div>
        )}
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="bg-zinc-950/70 text-zinc-500 border-b border-zinc-800">
              <tr>
                <th className="text-left px-3 py-2">Timeframe</th>
                <th className="text-left px-2 py-2">Status</th>
                <th className="text-right px-2 py-2">Train Bars</th>
                <th className="text-right px-2 py-2">XGB Acc / AUC</th>
                <th className="text-right px-2 py-2">LSTM MAE</th>
                <th className="text-right px-2 py-2">High-Conf Acc</th>
                <th className="text-right px-3 py-2">Actions</th>
              </tr>
            </thead>
            <tbody>
              {(meta?.timeframeMatrix || []).map((row) => (
                <tr
                  key={row.timeframe}
                  className={cn(
                    'border-b border-zinc-800/60',
                    row.active ? 'bg-emerald-500/5' : 'hover:bg-zinc-800/30',
                  )}
                >
                  <td className="px-3 py-2 font-mono font-bold text-zinc-100">
                    {row.timeframe}
                    {row.active && (
                      <span className="ml-2 rounded border border-emerald-500/40 bg-emerald-500/15 px-1.5 py-0.5 text-[9px] text-emerald-300">
                        ACTIVE
                      </span>
                    )}
                  </td>
                  <td className="px-2 py-2">
                    {row.trained ? (
                      <span className="inline-flex items-center gap-1 text-emerald-400 text-[11px]">
                        <CheckCircle2 className="h-3 w-3" /> XGB + LSTM
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 text-zinc-500 text-[11px]">
                        <AlertTriangle className="h-3 w-3 text-amber-400/70" /> Untrained
                      </span>
                    )}
                  </td>
                  <td className="px-2 py-2 text-right font-mono text-zinc-300">
                    {row.trainBars ? row.trainBars.toLocaleString() : '—'}
                  </td>
                  <td className="px-2 py-2 text-right font-mono text-zinc-200">
                    {row.xgbValAcc != null ? `${(row.xgbValAcc * 100).toFixed(1)}% / ${row.xgbValAuc?.toFixed(3)}` : '—'}
                  </td>
                  <td className="px-2 py-2 text-right font-mono text-zinc-300">
                    {row.lstmMaeBps != null ? `${row.lstmMaeBps.toFixed(1)} bps` : '—'}
                  </td>
                  <td className="px-2 py-2 text-right font-mono font-semibold text-emerald-400">
                    {row.highConfAcc != null ? `${(row.highConfAcc * 100).toFixed(1)}%` : '—'}
                  </td>
                  <td className="px-3 py-2 text-right space-x-1.5">
                    {!row.active && (
                      <button
                        onClick={() => switchTf(row.timeframe)}
                        className="rounded border border-zinc-700 bg-zinc-800 px-2 py-0.5 text-[10px] text-zinc-200 hover:bg-zinc-700"
                      >
                        Use
                      </button>
                    )}
                    <button
                      onClick={() => triggerTrain(row.timeframe)}
                      disabled={job?.running || startingTrain !== null}
                      className="rounded border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-semibold text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-40"
                    >
                      {row.trained ? 'Retrain' : 'Train'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
        <div className="lg:col-span-8 space-y-3">
          {/* Exact Per-Prediction Explainability: TreeSHAP + LSTM Layer Attribution */}
          <Panel
            title="Live ML Layer Explainability (TreeSHAP + LSTM Attribution)"
            subtitle={`${activeSymbol} · ${ml?.timeframe ?? '5m'}${ml?.timeframeMatched === false ? ` (fallback ${ml.modelTimeframe} model)` : ' (exact TF match)'}`}
            icon={<BarChart3 className="h-4 w-4" />}
          >
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {/* Left: XGBoost Exact TreeSHAP Waterfall */}
              <div className="space-y-2">
                <div className="flex items-center justify-between text-[10px] uppercase tracking-wider text-zinc-400">
                  <span>XGBoost Per-Bar TreeSHAP (Log-Odds)</span>
                  <span className="font-mono text-zinc-500">
                    P(up) = {ml?.xgbProbUp != null ? `${(ml.xgbProbUp * 100).toFixed(1)}%` : '—'}
                  </span>
                </div>
                {shapEntries.length > 0 ? (
                  shapEntries.map(([feat, shap]) => {
                    const pos = shap >= 0
                    const pct = Math.min(100, (Math.abs(shap) / maxShap) * 100)
                    const val = ml?.features?.[feat]
                    return (
                      <div key={feat} className="space-y-0.5">
                        <div className="flex items-center justify-between text-[11px] font-mono">
                          <span className="text-zinc-200">
                            {feat}{' '}
                            <span className="text-[10px] text-zinc-500">
                              ({val !== undefined ? (Math.abs(val) < 0.01 && val !== 0 ? val.toFixed(4) : val.toFixed(2)) : '—'})
                            </span>
                          </span>
                          <span className={pos ? 'text-emerald-400' : 'text-rose-400'}>
                            {pos ? '+' : ''}{shap.toFixed(4)}
                          </span>
                        </div>
                        <div className="relative h-1.5 w-full rounded-full bg-zinc-800 overflow-hidden">
                          <div className="absolute inset-y-0 left-1/2 w-px bg-zinc-600" />
                          <div
                            className={cn('absolute inset-y-0', pos ? 'left-1/2 bg-emerald-500' : 'bg-rose-500')}
                            style={pos ? { width: `${pct / 2}%` } : { right: '50%', width: `${pct / 2}%` }}
                          />
                        </div>
                      </div>
                    )
                  })
                ) : (
                  <div className="text-xs text-zinc-500 py-4">Awaiting live XGBoost SHAP values…</div>
                )}
              </div>

              {/* Right: PyTorch LSTM Layer & Temporal Window Attribution */}
              <div className="space-y-3">
                <div className="flex items-center justify-between text-[10px] uppercase tracking-wider text-zinc-400">
                  <span>PyTorch LSTM 32-Bar Layer Attribution</span>
                  <span className="font-mono text-zinc-500">
                    ||h₂|| = {ml?.explain?.lstmLayers?.hiddenNorm?.toFixed(2) ?? '—'} · z = {ml?.explain?.lstmLayers?.predZScore?.toFixed(2) ?? '—'}
                  </span>
                </div>

                {/* Temporal Recency Focus Bar */}
                {temporal && (
                  <div className="rounded border border-zinc-800 bg-zinc-950/70 p-2.5 space-y-1.5">
                    <div className="text-[10px] text-zinc-400">Sequence Window Attention (32 Bars)</div>
                    <div className="flex h-2 w-full rounded-full overflow-hidden bg-zinc-800">
                      <div className="bg-emerald-400" style={{ width: `${temporal.recent4Bars * 100}%` }} title="Last 4 bars" />
                      <div className="bg-emerald-600/70" style={{ width: `${temporal.mid12Bars * 100}%` }} title="Mid 12 bars" />
                      <div className="bg-zinc-600" style={{ width: `${temporal.early16Bars * 100}%` }} title="Early 16 bars" />
                    </div>
                    <div className="flex justify-between text-[10px] font-mono text-zinc-400">
                      <span>Recent 4: <b className="text-emerald-300">{(temporal.recent4Bars * 100).toFixed(0)}%</b></span>
                      <span>Mid 12: <b className="text-zinc-200">{(temporal.mid12Bars * 100).toFixed(0)}%</b></span>
                      <span>Early 16: <b className="text-zinc-400">{(temporal.early16Bars * 100).toFixed(0)}%</b></span>
                    </div>
                  </div>
                )}

                {/* Per-Feature LSTM Gradient Saliency */}
                <div className="space-y-1.5">
                  {lstmAttr.length > 0 ? (
                    lstmAttr.map(([feat, share]) => (
                      <div key={feat} className="space-y-0.5">
                        <div className="flex justify-between text-[11px] font-mono">
                          <span className="text-zinc-300">
                            {feat} <span className="text-[9px] text-zinc-500">{FEATURE_HELP[feat] || ''}</span>
                          </span>
                          <span className="text-zinc-300">{(share * 100).toFixed(1)}%</span>
                        </div>
                        <div className="h-1.5 rounded-full bg-zinc-800 overflow-hidden">
                          <div className="h-full bg-emerald-500/80" style={{ width: `${Math.min(100, share * 300)}%` }} />
                        </div>
                      </div>
                    ))
                  ) : (
                    <div className="text-xs text-zinc-500 py-4">Awaiting live LSTM layer attribution…</div>
                  )}
                </div>
              </div>
            </div>
          </Panel>

          {/* Time-Series Store Audit */}
          <Panel
            title="Persistent UTC Time-Series Store"
            subtitle="Idempotent (symbol, timeframe, open_time_ms) OHLCV store · gap & freshness monitoring"
            icon={<Database className="h-4 w-4" />}
            bodyClassName="p-0"
          >
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="bg-zinc-950/70 text-zinc-500 border-b border-zinc-800">
                  <tr>
                    <th className="text-left px-3 py-2">Symbol</th>
                    <th className="text-left px-2 py-2">TF</th>
                    <th className="text-right px-2 py-2">Stored Bars</th>
                    <th className="text-right px-2 py-2">Missing Gaps</th>
                    <th className="text-right px-3 py-2">Freshness</th>
                  </tr>
                </thead>
                <tbody>
                  {(meta?.timeseries || []).length === 0 ? (
                    <tr>
                      <td colSpan={5} className="px-3 py-4 text-center text-zinc-500">
                        Ingesting initial OHLCV bars into local UTC store…
                      </td>
                    </tr>
                  ) : (
                    (meta?.timeseries || []).map((s) => (
                      <tr key={`${s.symbol}-${s.timeframe}`} className="border-b border-zinc-800/60">
                        <td className="px-3 py-1.5 font-mono font-semibold text-zinc-200">{s.symbol}</td>
                        <td className="px-2 py-1.5 font-mono text-zinc-400">{s.timeframe}</td>
                        <td className="px-2 py-1.5 text-right font-mono text-zinc-200">{s.bars.toLocaleString()}</td>
                        <td className={cn('px-2 py-1.5 text-right font-mono', s.missingBars > 0 ? 'text-amber-400' : 'text-emerald-400')}>
                          {s.missingBars}
                        </td>
                        <td className="px-3 py-1.5 text-right font-mono">
                          <span className={s.isFresh ? 'text-emerald-400' : 'text-amber-400'}>
                            {s.isFresh ? 'FRESH' : `${s.ageSeconds}s old`}
                          </span>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </Panel>
        </div>

        <div className="lg:col-span-4 space-y-3">
          <AgentRoster />
        </div>
      </div>
    </div>
  )
}
