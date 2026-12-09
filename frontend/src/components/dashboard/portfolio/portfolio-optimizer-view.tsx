'use client'

import * as React from 'react'
import {
  PieChart,
  Play,
  Plus,
  X,
  Loader2,
  Sparkles,
  CheckCircle2,
  RefreshCw,
  Search,
  Database,
  AlertTriangle,
} from 'lucide-react'
import {
  ResponsiveContainer,
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  Legend,
} from 'recharts'
import { Panel, StatTile } from '../layout/panel'
import { fmtPct } from '../layout/format'
import { toast } from 'sonner'
import { cn } from '@/lib/utils'

interface Preset {
  name: string
  assetClass: string
  source: string
  currency: string
  symbols: string[]
  dynamic?: boolean
}

interface DataSourceInfo {
  id: string
  name: string
  kind: string
  connected: boolean
  isActive: boolean
  environment?: string | null
  label?: string | null
  hasCredentials?: boolean
}

interface TickerCatalog {
  symbol: string
  name: string
  market: string
  sector?: string
  assetClass?: string
  currency?: string
  price?: number | null
  changePct?: number | null
  volume?: number | null
  source: string
}

interface AllocationRow {
  symbol: string
  name?: string
  assetClass?: string
  currency?: string
  dataSource?: string
  weight: number
  allocatedAmount: number
  lastPrice: number
  estShares: number
  annualReturn: number
  annualVolatility: number
  avgCorrelation: number
  riskContribution: number
  reason: string
}

interface OptimizationHistoryRow {
  id: string
  method: string
  lookback_period: string
  capital: number
  expected_return: number
  expected_vol: number
  sharpe_ratio: number
  benchmark_symbol: string
  created_at: number
  weights?: Array<{ symbol: string; target_weight: number }>
}

interface OptimizationResult {
  ok: boolean
  id?: string
  method: string
  methodLabel: string
  period: string
  capital: number
  currency?: string
  tradingDays: number
  tradingDaysPerYear?: number
  shrinkageAlpha: number
  riskFreeRate?: number
  riskFreeSource?: string
  dataSources?: string[]
  requestedSource?: string
  benchmarkSymbol: string
  benchmarkName?: string
  benchmarkSource?: string
  droppedSymbols: string[]
  summary: {
    expectedReturn: number
    expectedVolatility: number
    sharpeRatio: number
    maxDrawdown: number
    totalBacktestReturn: number
    equalWeightSharpe: number
    equalWeightReturn: number
    benchmarkReturn: number | null
  }
  allocations: AllocationRow[]
  correlationMatrix: { symbols: string[]; values: number[][] }
  equityCurve: Array<{ date: string; optimized: number; equalWeight: number; benchmark?: number }>
  explanation: string
  error?: string
}

const METHODS = [
  { id: 'markowitz_shrunk', label: 'Max Sharpe (Ledoit-Wolf)', hint: 'Optimal return/risk with shrunk covariance' },
  { id: 'hrp', label: 'Hierarchical Risk Parity', hint: 'Clustering allocation — never inverts matrix' },
  { id: 'min_var', label: 'Min Variance', hint: 'Lowest possible portfolio volatility' },
  { id: 'inv_vol', label: 'Inverse Volatility', hint: 'Weights proportional to 1 / volatility' },
]

const WEIGHT_COLORS = [
  'bg-emerald-500',
  'bg-sky-500',
  'bg-amber-500',
  'bg-violet-500',
  'bg-rose-500',
  'bg-cyan-500',
  'bg-lime-500',
  'bg-pink-500',
]

function currencySymbol(code?: string): string {
  const c = (code || 'USD').toUpperCase()
  if (c === 'USDT' || c === 'USDC' || c === 'BUSD' || c === 'USD') return '$'
  try {
    const parts = new Intl.NumberFormat('en-US', { style: 'currency', currency: c }).formatToParts(0)
    return parts.find((p) => p.type === 'currency')?.value || `${c} `
  } catch {
    return `${c} `
  }
}

export function PortfolioOptimizerView() {
  const [source, setSource] = React.useState('auto')
  const [sources, setSources] = React.useState<DataSourceInfo[]>([])
  const [presets, setPresets] = React.useState<Record<string, Preset>>({})
  const [catalog, setCatalog] = React.useState<TickerCatalog[]>([])
  const [history, setHistory] = React.useState<OptimizationHistoryRow[]>([])
  const [warnings, setWarnings] = React.useState<string[]>([])
  const [liveRfRate, setLiveRfRate] = React.useState<number | null>(null)
  const [liveRfSource, setLiveRfSource] = React.useState<string>('')
  const [loadingUniverse, setLoadingUniverse] = React.useState(true)

  // Starts empty — populated dynamically from Yahoo Finance / added exchanges / watchlist
  const [symbols, setSymbols] = React.useState<string[]>([])
  const [symbolCurrencyMap, setSymbolCurrencyMap] = React.useState<Record<string, string>>({})
  const [tickerInput, setTickerInput] = React.useState('')
  const [searchResults, setSearchResults] = React.useState<TickerCatalog[]>([])
  const [searching, setSearching] = React.useState(false)
  const [searchOpen, setSearchOpen] = React.useState(false)
  const searchBoxRef = React.useRef<HTMLDivElement>(null)
  const hasSeededSymbols = React.useRef(false)

  const [method, setMethod] = React.useState('markowitz_shrunk')
  const [period, setPeriod] = React.useState('1y')
  const [capital, setCapital] = React.useState(100000)
  const [maxWeight, setMaxWeight] = React.useState(0.4)
  const [benchmarkInput, setBenchmarkInput] = React.useState('')
  const [rfOverride, setRfOverride] = React.useState('')
  const [running, setRunning] = React.useState(false)
  const [result, setResult] = React.useState<OptimizationResult | null>(null)

  const loadUniverse = React.useCallback(async (targetSource: string, refresh = false) => {
    setLoadingUniverse(true)
    try {
      const qs = new URLSearchParams({
        source: targetSource,
        refresh: refresh ? 'true' : 'false',
      }).toString()
      const res = await fetch(`/api/portfolio-optimize?${qs}`, { cache: 'no-store' })
      const d = await res.json()
      if (d?.sources) setSources(d.sources)
      if (d?.presets) setPresets(d.presets)
      if (d?.tickers) {
        setCatalog(d.tickers)
        setSymbolCurrencyMap((prev) => {
          const next = { ...prev }
          for (const t of d.tickers as TickerCatalog[]) {
            if (t.symbol && t.currency) next[t.symbol.toUpperCase()] = t.currency.toUpperCase()
          }
          return next
        })
      }
      if (d?.history) setHistory(d.history)
      if (Array.isArray(d?.warnings)) setWarnings(d.warnings)
      if (typeof d?.riskFreeRate === 'number') setLiveRfRate(d.riskFreeRate)
      if (d?.riskFreeSource) setLiveRfSource(d.riskFreeSource)
      if (typeof d?.defaultCapital === 'number' && d.defaultCapital > 0 && !hasSeededSymbols.current) {
        setCapital(Math.round(d.defaultCapital))
      }

      // Dynamically pre-select the first live basket only on initial load
      if (!hasSeededSymbols.current && d?.presets) {
        const presetList = Object.values(d.presets) as Preset[]
        const first = presetList.find((p) => Array.isArray(p.symbols) && p.symbols.length >= 2)
        if (first) {
          setSymbols(first.symbols)
          hasSeededSymbols.current = true
          if (first.currency) {
            setSymbolCurrencyMap((prev) => {
              const next = { ...prev }
              for (const sym of first.symbols) {
                if (!next[sym.toUpperCase()]) next[sym.toUpperCase()] = first.currency.toUpperCase()
              }
              return next
            })
          }
        }
      }
    } catch {
      toast.error('Failed to load live market universe')
    } finally {
      setLoadingUniverse(false)
    }
  }, [])

  React.useEffect(() => {
    loadUniverse(source, false)
  }, [source, loadUniverse])

  // Debounced live search against Yahoo Finance + connected exchanges
  React.useEffect(() => {
    const q = tickerInput.trim()
    if (!q) {
      setSearchResults([])
      setSearching(false)
      return
    }
    const timer = setTimeout(async () => {
      setSearching(true)
      try {
        const qs = new URLSearchParams({ action: 'search', q, source, limit: '20' }).toString()
        const res = await fetch(`/api/portfolio-optimize?${qs}`, { cache: 'no-store' })
        const data = await res.json()
        const rows: TickerCatalog[] = data?.results || []
        setSearchResults(rows)
        setSearchOpen(true)
      } catch {
        setSearchResults([])
      } finally {
        setSearching(false)
      }
    }, 300)
    return () => clearTimeout(timer)
  }, [tickerInput, source])

  // Close search dropdown on outside click
  React.useEffect(() => {
    function onDocClick(e: MouseEvent) {
      if (searchBoxRef.current && !searchBoxRef.current.contains(e.target as Node)) {
        setSearchOpen(false)
      }
    }
    document.addEventListener('mousedown', onDocClick)
    return () => document.removeEventListener('mousedown', onDocClick)
  }, [])

  function addTicker(raw: string, meta?: TickerCatalog) {
    const clean = raw.trim().toUpperCase()
    if (!clean) return
    if (symbols.includes(clean)) {
      toast.info(`${clean} is already selected`)
      return
    }
    hasSeededSymbols.current = true
    setSymbols([...symbols, clean])
    if (meta?.currency) {
      setSymbolCurrencyMap((prev) => ({ ...prev, [clean]: meta.currency!.toUpperCase() }))
    }
    setTickerInput('')
    setSearchResults([])
    setSearchOpen(false)
  }

  function removeTicker(sym: string) {
    setSymbols(symbols.filter((s) => s !== sym))
  }

  function applyPreset(p: Preset) {
    hasSeededSymbols.current = true
    setSymbols(p.symbols)
    if (p.currency) {
      setSymbolCurrencyMap((prev) => {
        const next = { ...prev }
        for (const s of p.symbols) next[s.toUpperCase()] = p.currency.toUpperCase()
        return next
      })
    }
  }

  async function runOptimization() {
    if (symbols.length < 2) {
      toast.error('Select at least 2 symbols')
      return
    }
    setRunning(true)
    try {
      const parsedRf = rfOverride.trim() !== '' && !Number.isNaN(Number(rfOverride))
        ? Number(rfOverride) / 100
        : null
      const res = await fetch('/api/portfolio-optimize', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          symbols,
          method,
          period,
          capital,
          max_weight: maxWeight,
          source,
          benchmark: benchmarkInput.trim() || null,
          risk_free_rate: parsedRf,
        }),
      })
      const data: OptimizationResult = await res.json()
      if (data?.ok) {
        setResult(data)
        toast.success(`Optimized ${data.allocations.length} live assets`, {
          description: `Sharpe ${data.summary.sharpeRatio.toFixed(2)} · ${(data.dataSources || [source]).join(' + ').toUpperCase()}`,
        })
        // Refresh history list quietly
        fetch(`/api/portfolio-optimize?source=${encodeURIComponent(source)}&refresh=false`, { cache: 'no-store' })
          .then((r) => r.json())
          .then((d) => {
            if (d?.history) setHistory(d.history)
          })
          .catch(() => {})
      } else {
        toast.error('Optimization failed', { description: data?.error || 'Check ticker symbols and data source' })
      }
    } catch (e: any) {
      toast.error('Optimization error', { description: e?.message })
    } finally {
      setRunning(false)
    }
  }

  const quickSuggestions = React.useMemo(() => {
    return catalog.filter((t) => !symbols.includes(t.symbol)).slice(0, 10)
  }, [catalog, symbols])

  // Dynamic currency derived from live result or fetched metadata (never hardcoded by ticker suffix)
  const activeCurrency = React.useMemo(() => {
    if (result?.currency) return result.currency
    const ccys = symbols.map((s) => symbolCurrencyMap[s.toUpperCase()]).filter(Boolean)
    if (!ccys.length) return 'USD'
    const counts = new Map<string, number>()
    for (const c of ccys) counts.set(c, (counts.get(c) || 0) + 1)
    let best = ccys[0]
    let bestCount = 0
    for (const [c, cnt] of counts.entries()) {
      if (cnt > bestCount) {
        best = c
        bestCount = cnt
      }
    }
    return best
  }, [result?.currency, symbols, symbolCurrencyMap])

  const curSym = currencySymbol(activeCurrency)

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* Left: Live Universe & Optimization Controls */}
        <div className="lg:col-span-4 space-y-4">
          <Panel
            title="Live Asset Selection"
            subtitle="Global Stocks, NSE India, ETFs & Connected Exchanges"
            icon={<PieChart className="h-4 w-4" />}
            actions={
              <button
                onClick={() => loadUniverse(source, true)}
                disabled={loadingUniverse}
                title="Refresh live screeners & exchange markets"
                className="inline-flex items-center gap-1 rounded border border-zinc-800 bg-zinc-900 px-2 py-1 text-[10px] text-zinc-300 hover:border-emerald-500/40 hover:text-emerald-300 disabled:opacity-50"
              >
                <RefreshCw className={cn('h-3 w-3', loadingUniverse && 'animate-spin')} />
                Refresh
              </button>
            }
          >
            <div className="space-y-3">
              {/* Dynamic Data Source Selector */}
              <div>
                <div className="text-[10px] uppercase tracking-wider text-zinc-500 mb-1.5 flex items-center gap-1.5">
                  <Database className="h-3 w-3 text-emerald-400" />
                  Market Data Source
                </div>
                <select
                  value={source}
                  onChange={(e) => setSource(e.target.value)}
                  className="w-full rounded-md border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-100 focus:border-emerald-500 focus:outline-none"
                >
                  {(sources.length
                    ? sources
                    : [
                        { id: 'auto', name: 'All Markets (Auto)', kind: 'auto', connected: true, isActive: true },
                        { id: 'yfinance', name: 'Global Equities, NSE, ETFs & Crypto', kind: 'yfinance', connected: true, isActive: false },
                      ]
                  ).map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                      {s.hasCredentials ? ' · Connected' : s.isActive && s.kind === 'ccxt' ? ' · Active' : ''}
                    </option>
                  ))}
                </select>
              </div>

              {/* Live Discovered Baskets */}
              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <span className="text-[10px] uppercase tracking-wider text-zinc-500">
                    Live Discovered Baskets
                  </span>
                  {loadingUniverse && (
                    <span className="inline-flex items-center gap-1 text-[10px] text-zinc-400">
                      <Loader2 className="h-3 w-3 animate-spin" /> Syncing…
                    </span>
                  )}
                </div>

                {loadingUniverse && Object.keys(presets).length === 0 ? (
                  <div className="grid grid-cols-2 gap-1.5">
                    {[0, 1, 2, 3].map((i) => (
                      <div key={i} className="h-11 rounded-md border border-zinc-800/70 bg-zinc-900/50 animate-pulse" />
                    ))}
                  </div>
                ) : Object.keys(presets).length === 0 ? (
                  <div className="rounded-md border border-zinc-800 bg-zinc-950/60 px-2.5 py-2 text-[11px] text-zinc-500">
                    No live baskets loaded for this source. Use live search below to add any symbol directly.
                  </div>
                ) : (
                  <div className="grid grid-cols-2 gap-1.5">
                    {Object.entries(presets).map(([key, p]) => (
                      <button
                        key={key}
                        onClick={() => applyPreset(p)}
                        className="rounded-md border border-zinc-800 bg-zinc-950/70 px-2 py-1.5 text-left text-[11px] text-zinc-300 hover:border-emerald-500/40 hover:bg-emerald-500/5 transition-colors"
                      >
                        <div className="font-semibold truncate">{p.name}</div>
                        <div className="text-[9px] text-zinc-500 flex items-center justify-between gap-1">
                          <span>{p.symbols.length} live</span>
                          <span className="uppercase font-mono text-emerald-400/80">
                            {p.source === 'yfinance' ? p.currency || 'MARKET' : p.source}
                          </span>
                        </div>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {/* Live Symbol Search */}
              <div ref={searchBoxRef} className="relative">
                <div className="text-[10px] uppercase tracking-wider text-zinc-500 mb-1">
                  Search Any Symbol (Stocks, NSE, ETFs, Crypto)
                </div>
                <div className="flex gap-1.5">
                  <div className="relative flex-1">
                    <Search className="h-3.5 w-3.5 text-zinc-500 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                    <input
                      value={tickerInput}
                      onChange={(e) => {
                        setTickerInput(e.target.value)
                        if (e.target.value.trim()) setSearchOpen(true)
                      }}
                      onFocus={() => {
                        if (searchResults.length > 0) setSearchOpen(true)
                      }}
                      onKeyDown={(e) => e.key === 'Enter' && addTicker(tickerInput)}
                      placeholder="Search any stock, ETF, index, or crypto…"
                      className="w-full rounded-md border border-zinc-700 bg-zinc-950 pl-8 pr-2.5 py-1.5 text-xs text-zinc-100 placeholder:text-zinc-600 focus:border-emerald-500 focus:outline-none"
                    />
                  </div>
                  <button
                    onClick={() => addTicker(tickerInput)}
                    className="inline-flex items-center gap-1 rounded bg-emerald-600 hover:bg-emerald-500 px-2.5 py-1.5 text-xs font-semibold text-white"
                  >
                    <Plus className="h-3.5 w-3.5" /> Add
                  </button>
                </div>

                {/* Live Search Results Dropdown */}
                {searchOpen && tickerInput.trim().length > 0 && (
                  <div className="absolute z-40 mt-1 w-full max-h-64 overflow-y-auto rounded-md border border-zinc-700 bg-zinc-900 shadow-2xl">
                    {searching ? (
                      <div className="px-3 py-3 text-center text-[11px] text-zinc-400">
                        <Loader2 className="h-3 w-3 animate-spin inline mr-1.5" />
                        Searching live markets…
                      </div>
                    ) : searchResults.length === 0 ? (
                      <div className="px-3 py-3 text-center text-[11px] text-zinc-500">
                        No matches found. Press Enter to add &ldquo;{tickerInput.trim().toUpperCase()}&rdquo; directly.
                      </div>
                    ) : (
                      searchResults.map((item) => {
                        const already = symbols.includes(item.symbol)
                        return (
                          <button
                            key={`${item.source}-${item.symbol}`}
                            type="button"
                            disabled={already}
                            onClick={() => addTicker(item.symbol, item)}
                            className={cn(
                              'w-full flex items-center justify-between gap-2 px-2.5 py-2 text-left text-[11px] border-b border-zinc-800 last:border-0 transition-colors',
                              already ? 'opacity-40 cursor-not-allowed' : 'hover:bg-zinc-800',
                            )}
                          >
                            <div className="min-w-0">
                              <div className="flex items-center gap-1.5">
                                <span className="font-mono font-bold text-zinc-100">{item.symbol}</span>
                                <span className="rounded bg-zinc-800 px-1 py-0.5 text-[9px] uppercase text-emerald-300">
                                  {item.source === 'yfinance' ? item.market || 'MARKET' : item.source}
                                </span>
                              </div>
                              <div className="text-[10px] text-zinc-400 truncate">{item.name}</div>
                            </div>
                            <div className="text-right shrink-0 font-mono">
                              {item.price ? (
                                <div className="text-[11px] text-zinc-200">
                                  {currencySymbol(item.currency)}
                                  {item.price >= 1 ? item.price.toFixed(2) : item.price.toFixed(5)}
                                </div>
                              ) : null}
                              {already ? (
                                <span className="text-[9px] text-emerald-400 font-semibold">SELECTED</span>
                              ) : (
                                <span className="text-[9px] text-zinc-500">{item.assetClass || 'ASSET'}</span>
                              )}
                            </div>
                          </button>
                        )
                      })
                    )}
                  </div>
                )}

                {/* Live quick-add chips from discovered catalog */}
                {!tickerInput.trim() && quickSuggestions.length > 0 && (
                  <div className="flex flex-wrap gap-1 mt-2">
                    {quickSuggestions.map((t) => (
                      <button
                        key={`${t.source}-${t.symbol}`}
                        onClick={() => addTicker(t.symbol, t)}
                        className="rounded border border-zinc-800 bg-zinc-900/70 px-1.5 py-0.5 text-[10px] text-zinc-400 hover:text-emerald-300 hover:border-emerald-500/40"
                        title={`${t.name} · ${t.market || t.source}`}
                      >
                        + {t.symbol}
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {/* Active symbols chips */}
              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <span className="text-[10px] uppercase tracking-wider text-zinc-500">
                    Selected Basket ({symbols.length})
                  </span>
                  {symbols.length > 0 && (
                    <button
                      onClick={() => setSymbols([])}
                      className="text-[10px] text-zinc-500 hover:text-rose-400"
                    >
                      Clear
                    </button>
                  )}
                </div>
                {symbols.length === 0 ? (
                  <div className="rounded-md border border-dashed border-zinc-800 px-2.5 py-2 text-[11px] text-zinc-500">
                    Pick a live basket or search symbols above (minimum 2).
                  </div>
                ) : (
                  <div className="flex flex-wrap gap-1.5">
                    {symbols.map((s) => (
                      <span
                        key={s}
                        className="inline-flex items-center gap-1 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2 py-1 text-[11px] font-mono text-emerald-200"
                      >
                        {s}
                        <button onClick={() => removeTicker(s)} className="text-zinc-400 hover:text-rose-400">
                          <X className="h-3 w-3" />
                        </button>
                      </span>
                    ))}
                  </div>
                )}
              </div>

              {warnings.length > 0 && (
                <div className="rounded border border-amber-500/30 bg-amber-500/5 px-2.5 py-1.5 text-[10px] text-amber-300 flex items-start gap-1.5">
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
                  <span className="truncate" title={warnings.join(' | ')}>
                    Partial feed warning ({warnings.length} source{warnings.length > 1 ? 's' : ''} timed out)
                  </span>
                </div>
              )}

              {/* Optimizer method */}
              <div className="border-t border-zinc-800 pt-3 space-y-2">
                <div className="text-[10px] uppercase tracking-wider text-zinc-500">Optimization Method</div>
                <div className="grid grid-cols-1 gap-1.5">
                  {METHODS.map((m) => (
                    <button
                      key={m.id}
                      onClick={() => setMethod(m.id)}
                      className={cn(
                        'rounded-md border px-2.5 py-1.5 text-left transition-colors',
                        method === m.id
                          ? 'border-emerald-500/60 bg-emerald-500/10 text-zinc-100'
                          : 'border-zinc-800 bg-zinc-950/70 text-zinc-400 hover:border-zinc-700',
                      )}
                    >
                      <div className="text-xs font-semibold">{m.label}</div>
                      <div className="text-[10px] opacity-70">{m.hint}</div>
                    </button>
                  ))}
                </div>
              </div>

              {/* Constraints */}
              <div className="grid grid-cols-3 gap-2 pt-1">
                <div>
                  <label className="text-[10px] uppercase text-zinc-500 block mb-1">Lookback</label>
                  <select
                    value={period}
                    onChange={(e) => setPeriod(e.target.value)}
                    className="w-full rounded-md border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-xs text-zinc-200"
                  >
                    <option value="3mo">3 Months</option>
                    <option value="6mo">6 Months</option>
                    <option value="1y">1 Year</option>
                    <option value="2y">2 Years</option>
                    <option value="3y">3 Years</option>
                  </select>
                </div>
                <div>
                  <label className="text-[10px] uppercase text-zinc-500 block mb-1">Capital ({curSym})</label>
                  <input
                    type="number"
                    value={capital}
                    onChange={(e) => setCapital(Number(e.target.value) || 10000)}
                    className="w-full rounded-md border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-xs text-zinc-200 font-mono"
                  />
                </div>
                <div>
                  <label className="text-[10px] uppercase text-zinc-500 block mb-1">Max Weight</label>
                  <input
                    type="number"
                    step={0.05}
                    min={0.1}
                    max={1}
                    value={maxWeight}
                    onChange={(e) => setMaxWeight(Number(e.target.value) || 0.4)}
                    className="w-full rounded-md border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-xs text-zinc-200 font-mono"
                  />
                </div>
              </div>

              {/* Dynamic Benchmark & Live Risk-Free Rate */}
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="text-[10px] uppercase text-zinc-500 block mb-1">Benchmark</label>
                  <input
                    value={benchmarkInput}
                    onChange={(e) => setBenchmarkInput(e.target.value)}
                    placeholder="Auto (live index)"
                    className="w-full rounded-md border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-xs text-zinc-200 placeholder:text-zinc-600 font-mono"
                  />
                </div>
                <div>
                  <label
                    className="text-[10px] uppercase text-zinc-500 block mb-1 truncate"
                    title={liveRfSource || 'Live Treasury yield'}
                  >
                    Risk-Free % {liveRfRate !== null ? `(Live ${(liveRfRate * 100).toFixed(2)}%)` : ''}
                  </label>
                  <input
                    type="number"
                    step={0.1}
                    value={rfOverride}
                    onChange={(e) => setRfOverride(e.target.value)}
                    placeholder={liveRfRate !== null ? `Auto ${(liveRfRate * 100).toFixed(2)}%` : 'Auto (live)'}
                    className="w-full rounded-md border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-xs text-zinc-200 placeholder:text-zinc-600 font-mono"
                  />
                </div>
              </div>

              <button
                onClick={runOptimization}
                disabled={running || symbols.length < 2}
                className="w-full inline-flex items-center justify-center gap-2 rounded bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 px-3 py-2 text-xs font-semibold text-white transition-colors"
              >
                {running ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
                {running ? 'Fetching Live Market Data & Optimizing…' : 'Run Portfolio Optimization'}
              </button>
            </div>
          </Panel>

          {/* Saved History from 3NF DB */}
          {history.length > 0 && (
            <Panel title="Recent Optimizations" subtitle="Persisted in 3NF database" bodyClassName="p-2 space-y-1.5">
              {history.slice(0, 5).map((h) => (
                <button
                  key={h.id}
                  onClick={() => {
                    const syms = (h.weights || []).map((w) => w.symbol).filter(Boolean)
                    if (syms.length >= 2) {
                      hasSeededSymbols.current = true
                      setSymbols(syms)
                      setMethod(h.method || 'markowitz_shrunk')
                      setPeriod(h.lookback_period || '1y')
                    }
                  }}
                  className="w-full rounded border border-zinc-800/80 bg-zinc-950/60 hover:border-emerald-500/40 px-2.5 py-1.5 text-left transition-colors"
                >
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="font-semibold text-zinc-200">{h.method}</span>
                    <span className="font-mono text-emerald-400">Sharpe {Number(h.sharpe_ratio).toFixed(2)}</span>
                  </div>
                  <div className="text-[10px] text-zinc-500 truncate font-mono">
                    {(h.weights || []).map((w) => w.symbol).join(', ') || h.benchmark_symbol}
                  </div>
                </button>
              ))}
            </Panel>
          )}
        </div>

        {/* Right: Optimization Analytics & Explainability */}
        <div className="lg:col-span-8 space-y-4">
          {!result ? (
            <Panel title="Portfolio Analytics & Explainability" subtitle="Ready to optimize" icon={<Sparkles className="h-4 w-4" />}>
              <div className="grid place-items-center h-80 text-center px-6">
                <div className="max-w-md space-y-2">
                  <PieChart className="h-8 w-8 text-emerald-400/70 mx-auto" />
                  <div className="text-sm font-semibold text-zinc-200">
                    Universal Live Quantitative Portfolio Optimizer
                  </div>
                  <p className="text-xs text-zinc-500 leading-relaxed">
                    Every symbol, basket, price history, benchmark index, and risk-free yield is fetched live from{' '}
                    <span className="text-zinc-300 font-medium">global markets</span> and your{' '}
                    <span className="text-zinc-300 font-medium">connected exchanges</span>. Pick a live basket or search any
                    stock, NSE ticker, ETF, index, or crypto pair, then click{' '}
                    <span className="text-emerald-400 font-semibold">Run Portfolio Optimization</span>.
                  </p>
                </div>
              </div>
            </Panel>
          ) : (
            <>
              {/* Explanation Banner */}
              <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/5 px-3.5 py-2.5 flex items-start justify-between gap-3">
                <div className="flex items-start gap-2.5">
                  <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0 mt-0.5" />
                  <div className="text-xs text-zinc-200 leading-relaxed">
                    <span className="font-semibold text-emerald-300">{result.methodLabel}:</span> {result.explanation}
                    {result.riskFreeSource && (
                      <div className="text-[10px] text-zinc-400 mt-1">
                        Risk-free rate: {((result.riskFreeRate ?? 0) * 100).toFixed(2)}% ({result.riskFreeSource})
                        {result.benchmarkSymbol ? ` · Benchmark: ${result.benchmarkName || result.benchmarkSymbol}` : ''}
                      </div>
                    )}
                  </div>
                </div>
                <div className="flex flex-wrap gap-1 shrink-0">
                  {(result.dataSources || []).map((ds) => (
                    <span
                      key={ds}
                      className="rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-mono uppercase text-emerald-300"
                    >
                      {ds === 'yfinance' ? 'MARKET FEED' : ds}
                    </span>
                  ))}
                </div>
              </div>

              {result.droppedSymbols && result.droppedSymbols.length > 0 && (
                <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs text-amber-200 flex items-center gap-2">
                  <AlertTriangle className="h-4 w-4 text-amber-400 shrink-0" />
                  <span>
                    Dropped symbols with insufficient overlapping history:{' '}
                    <span className="font-mono">{result.droppedSymbols.join(', ')}</span>
                  </span>
                </div>
              )}

              {/* KPI Strip */}
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                <StatTile
                  label="Expected Ann. Return"
                  value={
                    <span className={result.summary.expectedReturn >= 0 ? 'text-emerald-400' : 'text-rose-400'}>
                      {result.summary.expectedReturn >= 0 ? '+' : ''}{fmtPct(result.summary.expectedReturn, 1)}
                    </span>
                  }
                  hint={`Backtest: ${fmtPct(result.summary.totalBacktestReturn, 1)}`}
                />
                <StatTile
                  label="Ann. Volatility"
                  value={<span className="text-amber-300">{fmtPct(result.summary.expectedVolatility, 1)}</span>}
                  hint={`Shrinkage α=${result.shrinkageAlpha.toFixed(2)}`}
                />
                <StatTile
                  label="Sharpe Ratio"
                  value={<span className="text-emerald-300">{result.summary.sharpeRatio.toFixed(2)}</span>}
                  hint={`Equal-Wt: ${result.summary.equalWeightSharpe.toFixed(2)}`}
                />
                <StatTile
                  label="Max Drawdown"
                  value={<span className="text-rose-400">-{fmtPct(result.summary.maxDrawdown, 1)}</span>}
                  hint={`${result.tradingDays} days (${result.tradingDaysPerYear || 252}/yr)`}
                />
              </div>

              {/* Stacked Weight Bar + Equity Curve */}
              <Panel
                title="Backtest Equity Curve vs Live Benchmark"
                subtitle={`${result.period} · Optimized vs Equal-Weight${result.benchmarkSymbol ? ` vs ${result.benchmarkSymbol}` : ''}`}
              >
                <div className="mb-4">
                  <div className="flex h-3 w-full rounded-full overflow-hidden bg-zinc-800">
                    {result.allocations
                      .filter((a) => a.weight > 0.005)
                      .map((a, idx) => (
                        <div
                          key={a.symbol}
                          className={cn('h-full transition-all', WEIGHT_COLORS[idx % WEIGHT_COLORS.length])}
                          style={{ width: `${a.weight * 100}%` }}
                          title={`${a.symbol}: ${(a.weight * 100).toFixed(1)}%`}
                        />
                      ))}
                  </div>
                  <div className="flex flex-wrap gap-3 mt-2">
                    {result.allocations
                      .filter((a) => a.weight > 0.005)
                      .map((a, idx) => (
                        <span key={a.symbol} className="inline-flex items-center gap-1.5 text-[11px] text-zinc-300 font-mono">
                          <span className={cn('h-2 w-2 rounded-full', WEIGHT_COLORS[idx % WEIGHT_COLORS.length])} />
                          {a.symbol} <span className="text-zinc-500">{(a.weight * 100).toFixed(1)}%</span>
                        </span>
                      ))}
                  </div>
                </div>

                <div className="h-64 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={result.equityCurve}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#27272a" />
                      <XAxis dataKey="date" tick={{ fill: '#71717a', fontSize: 10 }} minTickGap={30} />
                      <YAxis tick={{ fill: '#71717a', fontSize: 10 }} domain={['auto', 'auto']} />
                      <Tooltip
                        contentStyle={{ background: '#18181b', border: '1px solid #3f3f46', borderRadius: 8, fontSize: 11 }}
                      />
                      <Legend wrapperStyle={{ fontSize: 11 }} />
                      <Line type="monotone" dataKey="optimized" name="Optimized" stroke="#10b981" strokeWidth={2} dot={false} />
                      <Line type="monotone" dataKey="equalWeight" name="Equal Weight" stroke="#38bdf8" strokeWidth={1.5} strokeDasharray="4 4" dot={false} />
                      {result.equityCurve[0]?.benchmark !== undefined && (
                        <Line
                          type="monotone"
                          dataKey="benchmark"
                          name={result.benchmarkSymbol || 'Benchmark'}
                          stroke="#f59e0b"
                          strokeWidth={1.5}
                          dot={false}
                        />
                      )}
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              </Panel>

              {/* Explainable Allocation Table */}
              <Panel title="Explainable Target Allocations" subtitle="Every weight explained by volatility, return, correlation & risk contribution" bodyClassName="p-0">
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead className="bg-zinc-900/70 text-zinc-500 border-b border-zinc-800">
                      <tr>
                        <th className="text-left px-3 py-2">Asset</th>
                        <th className="text-left px-2 py-2">Source</th>
                        <th className="text-right px-2 py-2">Weight</th>
                        <th className="text-right px-2 py-2">Allocation</th>
                        <th className="text-right px-2 py-2">Last Price</th>
                        <th className="text-right px-2 py-2">Ann. Ret</th>
                        <th className="text-right px-2 py-2">Ann. Vol</th>
                        <th className="text-right px-2 py-2">Risk %</th>
                        <th className="text-left px-3 py-2">Why This Weight?</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.allocations.map((a) => (
                        <tr key={a.symbol} className="border-b border-zinc-800/60 hover:bg-zinc-800/30">
                          <td className="px-3 py-2">
                            <div className="font-mono font-bold text-zinc-100">{a.symbol}</div>
                            {a.name && a.name !== a.symbol && (
                              <div className="text-[10px] text-zinc-500 truncate max-w-[140px]">{a.name}</div>
                            )}
                          </td>
                          <td className="px-2 py-2">
                            <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-[9px] font-mono uppercase text-zinc-300">
                              {a.dataSource === 'yfinance' ? 'MARKET' : a.dataSource || 'live'}
                            </span>
                          </td>
                          <td className="px-2 py-2 text-right font-mono font-bold text-emerald-400">
                            {(a.weight * 100).toFixed(1)}%
                          </td>
                          <td className="px-2 py-2 text-right font-mono text-zinc-200">
                            {curSym}{a.allocatedAmount.toLocaleString('en-US', { maximumFractionDigits: 0 })}
                          </td>
                          <td className="px-2 py-2 text-right font-mono text-zinc-300">
                            {currencySymbol(a.currency || result.currency)}
                            {a.lastPrice >= 1 ? a.lastPrice.toLocaleString('en-US', { maximumFractionDigits: 2 }) : a.lastPrice.toFixed(4)}
                          </td>
                          <td className={cn('px-2 py-2 text-right font-mono', a.annualReturn >= 0 ? 'text-emerald-400' : 'text-rose-400')}>
                            {a.annualReturn >= 0 ? '+' : ''}{(a.annualReturn * 100).toFixed(1)}%
                          </td>
                          <td className="px-2 py-2 text-right font-mono text-zinc-300">{(a.annualVolatility * 100).toFixed(1)}%</td>
                          <td className="px-2 py-2 text-right font-mono text-amber-300">{(a.riskContribution * 100).toFixed(1)}%</td>
                          <td className="px-3 py-2 text-[11px] text-zinc-400">{a.reason}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Panel>

              {/* Correlation Matrix */}
              <Panel title="Asset Correlation Matrix" subtitle="Diversification check (-1 inverse · 0 uncorrelated · +1 moves together)">
                <div className="overflow-x-auto">
                  <table className="w-full text-[11px] font-mono">
                    <thead>
                      <tr>
                        <th className="px-2 py-1 text-left text-zinc-500"></th>
                        {result.correlationMatrix.symbols.map((s) => (
                          <th key={s} className="px-2 py-1 text-center text-zinc-400">{s}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {result.correlationMatrix.symbols.map((rowSym, i) => (
                        <tr key={rowSym}>
                          <td className="px-2 py-1 text-zinc-400 font-semibold">{rowSym}</td>
                          {result.correlationMatrix.values[i].map((v, j) => {
                            const bg =
                              i === j
                                ? 'bg-zinc-800 text-zinc-400'
                                : v > 0.7
                                  ? 'bg-rose-500/20 text-rose-300'
                                  : v > 0.4
                                    ? 'bg-amber-500/15 text-amber-200'
                                    : 'bg-emerald-500/15 text-emerald-300'
                            return (
                              <td key={j} className={cn('px-2 py-1 text-center rounded', bg)}>
                                {v.toFixed(2)}
                              </td>
                            )
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Panel>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
