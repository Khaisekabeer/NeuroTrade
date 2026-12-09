'use client'

import * as React from 'react'
import { Code2, Play, Save, Plus, Trash2, Loader2, ShieldCheck } from 'lucide-react'
import { ResponsiveContainer, LineChart, Line, XAxis, YAxis, Tooltip, CartesianGrid, Legend } from 'recharts'
import { Panel, StatTile } from '../layout/panel'
import { signalBg } from '../layout/format'
import { toast } from 'sonner'
import { cn } from '@/lib/utils'

interface StrategyRecord {
  id: string
  name: string
  description: string
  code_python: string
  symbol: string
  timeframe: string
  is_active: boolean
  last_sharpe?: number | null
  last_return_pct?: number | null
  last_max_dd_pct?: number | null
  last_trades?: number | null
}

interface BacktestOut {
  ok: boolean
  error?: string
  symbol?: string
  timeframe?: string
  bars?: number
  summary?: {
    totalReturnPct: number
    buyHoldReturnPct: number
    sharpe: number
    maxDrawdownPct: number
    winRatePct: number
    totalTrades: number
    finalEquity: number
  }
  latestSignal?: { signal: string; rawScore: number; confidence: number; reason: string }
  equityCurve?: Array<{ date: string; strategy: number; buyHold: number }>
  recentTrades?: Array<{
    entryTime: string
    exitTime: string
    side: string
    entryPrice: number
    exitPrice: number
    returnPct: number
  }>
  explanation?: string
}

const STARTER_CODE = `def generate_signals(df):
    """Write any quantitative signal using pandas (pd), numpy (np), ta, or math."""
    close = df["close"].astype(float)
    fast = ta.trend.EMAIndicator(close, window=10).ema_indicator()
    slow = ta.trend.EMAIndicator(close, window=30).ema_indicator()
    rsi = ta.momentum.RSIIndicator(close, window=14).rsi()

    signal = pd.Series(0.0, index=df.index)
    signal[(fast > slow) & (rsi < 70)] = 0.8
    signal[(fast < slow) & (rsi > 30)] = -0.8

    conf = ((fast - slow).abs() / close * 50).clip(0.2, 0.95)
    return pd.DataFrame({"signal": signal, "confidence": conf, "reason": "Custom EMA(10/30) + RSI"}, index=df.index)
`

export function StrategyStudioView() {
  const [strategies, setStrategies] = React.useState<StrategyRecord[]>([])
  const [selectedId, setSelectedId] = React.useState<string | null>(null)
  const [name, setName] = React.useState('My Python Strategy')
  const [description, setDescription] = React.useState('Custom quantitative signal strategy')
  const [symbol, setSymbol] = React.useState('BTC-USD')
  const [timeframe, setTimeframe] = React.useState('1d')
  const [period, setPeriod] = React.useState('1y')
  const [feeBps, setFeeBps] = React.useState(6)
  const [allowShort, setAllowShort] = React.useState(true)
  const [code, setCode] = React.useState(STARTER_CODE)
  const [running, setRunning] = React.useState(false)
  const [saving, setSaving] = React.useState(false)
  const [bt, setBt] = React.useState<BacktestOut | null>(null)

  async function loadStrategies() {
    try {
      const res = await fetch('/api/strategies', { cache: 'no-store' })
      const data = await res.json()
      const list: StrategyRecord[] = data?.strategies || []
      setStrategies(list)
      if (!selectedId && list.length > 0) {
        selectStrategy(list[0])
      }
    } catch {
      // ignore
    }
  }

  React.useEffect(() => {
    loadStrategies()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  function selectStrategy(s: StrategyRecord) {
    setSelectedId(s.id)
    setName(s.name)
    setDescription(s.description)
    setSymbol(s.symbol)
    setTimeframe(s.timeframe)
    setCode(s.code_python)
    setBt(null)
  }

  function createNew() {
    setSelectedId(null)
    setName('New Python Strategy')
    setDescription('Custom signal using pandas + ta')
    setSymbol('RELIANCE.NS')
    setTimeframe('1d')
    setCode(STARTER_CODE)
    setBt(null)
  }

  async function runBacktest() {
    setRunning(true)
    try {
      const res = await fetch('/api/strategies', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action: 'backtest',
          code_python: code,
          symbol,
          timeframe,
          period,
          fee_bps: feeBps,
          allow_short: allowShort,
        }),
      })
      const data: BacktestOut = await res.json()
      setBt(data)
      if (data?.ok) {
        toast.success('Backtest completed', {
          description: `Return ${data.summary?.totalReturnPct}% · Sharpe ${data.summary?.sharpe}`,
        })
      } else {
        toast.error('Backtest failed', { description: data?.error || 'Check Python syntax' })
      }
    } catch (e: any) {
      toast.error('Backtest error', { description: e?.message })
    } finally {
      setRunning(false)
    }
  }

  async function saveStrategy() {
    setSaving(true)
    try {
      const res = await fetch('/api/strategies', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          id: selectedId,
          name,
          description,
          code_python: code,
          symbol,
          timeframe,
          last_sharpe: bt?.summary?.sharpe ?? null,
          last_return_pct: bt?.summary?.totalReturnPct ?? null,
          last_max_dd_pct: bt?.summary?.maxDrawdownPct ?? null,
          last_trades: bt?.summary?.totalTrades ?? null,
        }),
      })
      const data = await res.json()
      if (data?.ok) {
        setSelectedId(data.strategy.id)
        toast.success(`Saved "${name}" to 3NF DB`)
        loadStrategies()
      } else {
        toast.error('Validation failed', { description: data?.error })
      }
    } catch (e: any) {
      toast.error('Save failed', { description: e?.message })
    } finally {
      setSaving(false)
    }
  }

  async function removeStrategy(id: string) {
    await fetch(`/api/strategies?id=${encodeURIComponent(id)}`, { method: 'DELETE' })
    toast.success('Strategy deleted')
    if (selectedId === id) createNew()
    loadStrategies()
  }

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      {/* Left: Saved Strategies */}
      <div className="lg:col-span-3 space-y-3">
        <Panel
          title="Strategy Library"
          subtitle={`${strategies.length} saved`}
          icon={<Code2 className="h-4 w-4" />}
          actions={
            <button
              onClick={createNew}
              className="inline-flex items-center gap-1 rounded border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-semibold text-emerald-300 hover:bg-emerald-500/20"
            >
              <Plus className="h-3 w-3" /> New
            </button>
          }
          bodyClassName="p-2"
        >
          <div className="space-y-1.5">
            {strategies.map((s) => (
              <div
                key={s.id}
                onClick={() => selectStrategy(s)}
                className={cn(
                  'rounded-lg border p-2.5 cursor-pointer transition-colors',
                  selectedId === s.id
                    ? 'border-emerald-500/60 bg-emerald-500/10'
                    : 'border-zinc-800 bg-zinc-950/70 hover:border-zinc-700',
                )}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="text-xs font-semibold text-zinc-100 leading-tight">{s.name}</div>
                  <button
                    onClick={(e) => {
                      e.stopPropagation()
                      removeStrategy(s.id)
                    }}
                    className="text-zinc-600 hover:text-rose-400"
                    title="Delete strategy"
                  >
                    <Trash2 className="h-3 w-3" />
                  </button>
                </div>
                <div className="text-[10px] text-zinc-500 mt-1 line-clamp-2">{s.description}</div>
                <div className="flex items-center gap-2 mt-2 text-[10px] font-mono">
                  <span className="px-1.5 py-0.5 rounded bg-zinc-800 text-zinc-300">{s.symbol}</span>
                  <span className="text-zinc-500">{s.timeframe}</span>
                  {s.last_sharpe != null && (
                    <span className="ml-auto text-emerald-400">SR {Number(s.last_sharpe).toFixed(2)}</span>
                  )}
                </div>
              </div>
            ))}
          </div>
        </Panel>
      </div>

      {/* Right: Editor + Backtest Results */}
      <div className="lg:col-span-9 space-y-4">
        <Panel
          title="Python Strategy Studio"
          subtitle="AST-sandboxed · numpy, pandas, ta, math · zero look-ahead backtester"
          icon={<Code2 className="h-4 w-4" />}
          actions={
            <div className="flex items-center gap-2">
              <button
                onClick={saveStrategy}
                disabled={saving}
                className="inline-flex items-center gap-1.5 rounded-md border border-zinc-700 bg-zinc-800 hover:bg-zinc-700 px-2.5 py-1 text-xs font-semibold text-zinc-200"
              >
                {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                Save
              </button>
              <button
                onClick={runBacktest}
                disabled={running}
                className="inline-flex items-center gap-1.5 rounded bg-emerald-600 hover:bg-emerald-500 px-3 py-1 text-xs font-semibold text-white"
              >
                {running ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
                Run Backtest
              </button>
            </div>
          }
        >
          <div className="space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-6 gap-2">
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Strategy Name"
                className="sm:col-span-2 rounded-md border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-100"
              />
              <input
                value={symbol}
                onChange={(e) => setSymbol(e.target.value)}
                placeholder="Symbol (BTC-USD / RELIANCE.NS)"
                className="rounded-md border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs font-mono text-zinc-100"
              />
              <select
                value={timeframe}
                onChange={(e) => setTimeframe(e.target.value)}
                className="rounded-md border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-xs text-zinc-200"
              >
                <option value="1d">1d (Daily)</option>
                <option value="1h">1h</option>
                <option value="15m">15m</option>
                <option value="5m">5m</option>
              </select>
              <select
                value={period}
                onChange={(e) => setPeriod(e.target.value)}
                className="rounded-md border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-xs text-zinc-200"
              >
                <option value="6mo">6 Months</option>
                <option value="1y">1 Year</option>
                <option value="2y">2 Years</option>
              </select>
              <label className="flex items-center justify-center gap-1.5 rounded-md border border-zinc-800 bg-zinc-950/70 px-2 text-[11px] text-zinc-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={allowShort}
                  onChange={(e) => setAllowShort(e.target.checked)}
                  className="accent-emerald-500"
                />
                Allow Short
              </label>
            </div>

            <div className="flex items-center justify-between text-[10px] text-zinc-500">
              <span className="flex items-center gap-1 text-emerald-400/90">
                <ShieldCheck className="h-3.5 w-3.5" /> AST Sandbox Active (only pd, np, ta, math allowed)
              </span>
              <div className="flex items-center gap-2">
                <span>Fee (bps):</span>
                <input
                  type="number"
                  value={feeBps}
                  onChange={(e) => setFeeBps(Number(e.target.value) || 0)}
                  className="w-14 rounded border border-zinc-700 bg-zinc-950 px-1.5 py-0.5 text-[11px] font-mono text-zinc-200"
                />
              </div>
            </div>

            <textarea
              value={code}
              onChange={(e) => setCode(e.target.value)}
              spellCheck={false}
              rows={13}
              className="w-full rounded-lg border border-zinc-800 bg-[#0c0d10] p-3 font-mono text-xs leading-relaxed text-emerald-200 focus:border-emerald-500/60 focus:outline-none"
            />
          </div>
        </Panel>

        {bt && !bt.ok && (
          <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-200 font-mono">
            {bt.error}
          </div>
        )}

        {bt?.ok && bt.summary && (
          <>
            <div className="rounded-xl border border-zinc-800 bg-zinc-900/70 px-4 py-2.5 text-xs text-zinc-300 flex flex-wrap items-center justify-between gap-2">
              <span>{bt.explanation}</span>
              {bt.latestSignal && (
                <span className={cn('rounded border px-2 py-0.5 text-[10px] font-bold', signalBg(bt.latestSignal.signal))}>
                  LATEST: {bt.latestSignal.signal} ({(bt.latestSignal.confidence * 100).toFixed(0)}%)
                </span>
              )}
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
              <StatTile
                label="Strategy Return"
                value={
                  <span className={bt.summary.totalReturnPct >= 0 ? 'text-emerald-400' : 'text-rose-400'}>
                    {bt.summary.totalReturnPct >= 0 ? '+' : ''}{bt.summary.totalReturnPct.toFixed(2)}%
                  </span>
                }
                hint={`Buy&Hold: ${bt.summary.buyHoldReturnPct >= 0 ? '+' : ''}${bt.summary.buyHoldReturnPct.toFixed(2)}%`}
              />
              <StatTile label="Sharpe Ratio" value={<span className="text-emerald-300">{bt.summary.sharpe.toFixed(2)}</span>} />
              <StatTile label="Max Drawdown" value={<span className="text-rose-400">-{bt.summary.maxDrawdownPct.toFixed(2)}%</span>} />
              <StatTile label="Win Rate" value={<span className="text-zinc-100">{bt.summary.winRatePct.toFixed(1)}%</span>} />
              <StatTile label="Trades" value={<span className="text-zinc-100">{bt.summary.totalTrades}</span>} />
            </div>

            {bt.equityCurve && bt.equityCurve.length > 1 && (
              <Panel title="Strategy Equity Curve vs Buy & Hold" subtitle={`${bt.symbol} · ${bt.bars} bars`}>
                <div className="h-56 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={bt.equityCurve}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#27272a" />
                      <XAxis dataKey="date" tick={{ fill: '#71717a', fontSize: 10 }} minTickGap={30} />
                      <YAxis tick={{ fill: '#71717a', fontSize: 10 }} domain={['auto', 'auto']} />
                      <Tooltip contentStyle={{ background: '#18181b', border: '1px solid #3f3f46', borderRadius: 8, fontSize: 11 }} />
                      <Legend wrapperStyle={{ fontSize: 11 }} />
                      <Line type="monotone" dataKey="strategy" name="Strategy" stroke="#10b981" strokeWidth={2} dot={false} />
                      <Line type="monotone" dataKey="buyHold" name="Buy & Hold" stroke="#71717a" strokeWidth={1.5} strokeDasharray="4 4" dot={false} />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              </Panel>
            )}
          </>
        )}
      </div>
    </div>
  )
}
