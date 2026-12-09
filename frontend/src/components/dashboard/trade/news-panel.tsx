'use client'

import * as React from 'react'
import { Newspaper, Loader2, ExternalLink, Search, RefreshCw } from 'lucide-react'
import { Panel } from '../layout/panel'
import { useDashboard } from '@/lib/dashboard-store'
import { cn } from '@/lib/utils'

interface NewsItem {
  title: string
  url: string
  source: string
  publishedAt: string
  sentiment: 'BULLISH' | 'BEARISH' | 'NEUTRAL'
  score: number
}

interface NewsResponse {
  symbol: string
  query?: string
  items?: NewsItem[]
  headlines: string[]
  count: number
  cachedAt: number
  searxngConfigured?: boolean
  sources: string[]
}

function relTime(iso: string): string {
  if (!iso) return ''
  const ms = Date.parse(iso)
  if (!Number.isFinite(ms)) return ''
  const diff = Math.max(0, Math.floor((Date.now() - ms) / 1000))
  if (diff < 60) return `${diff}s ago`
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`
  return `${Math.floor(diff / 86400)}d ago`
}

export function NewsPanel() {
  const activeSymbol = useDashboard((s) => s.activeSymbol)
  const [data, setData] = React.useState<NewsResponse | null>(null)
  const [loading, setLoading] = React.useState(false)
  const [queryInput, setQueryInput] = React.useState('')
  const [activeQuery, setActiveQuery] = React.useState('')
  const [filter, setFilter] = React.useState<'ALL' | 'BULLISH' | 'BEARISH'>('ALL')

  const fetchNews = React.useCallback(
    async (force = false, qOverride?: string) => {
      if (!activeSymbol) return
      setLoading(true)
      try {
        const q = qOverride !== undefined ? qOverride : activeQuery
        const params = new URLSearchParams({ symbol: activeSymbol })
        if (force) params.set('refresh', 'true')
        if (q.trim()) params.set('q', q.trim())
        const res = await fetch(`/api/news?${params.toString()}`)
        if (res.ok) {
          const json: NewsResponse = await res.json()
          setData(json)
        }
      } catch (e) {
        console.error('Failed to fetch news', e)
      } finally {
        setLoading(false)
      }
    },
    [activeSymbol, activeQuery],
  )

  React.useEffect(() => {
    setQueryInput('')
    setActiveQuery('')
    fetchNews(false, '')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSymbol])

  React.useEffect(() => {
    const iv = setInterval(() => fetchNews(false), 180000)
    return () => clearInterval(iv)
  }, [fetchNews])

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault()
    const trimmed = queryInput.trim()
    setActiveQuery(trimmed)
    fetchNews(true, trimmed)
  }

  // Normalize items (supports both rich items[] and legacy headlines[])
  const items: NewsItem[] = React.useMemo(() => {
    if (data?.items && data.items.length > 0) return data.items
    return (data?.headlines ?? []).map((title) => ({
      title,
      url: `https://duckduckgo.com/?q=${encodeURIComponent(title)}`,
      source: 'News',
      publishedAt: '',
      sentiment: 'NEUTRAL' as const,
      score: 0,
    }))
  }, [data])

  const filtered = React.useMemo(() => {
    if (filter === 'ALL') return items
    return items.filter((it) => it.sentiment === filter)
  }, [items, filter])

  return (
    <Panel
      title="Live Market News"
      subtitle={`${activeSymbol} · Click any headline to open source`}
      icon={<Newspaper className="h-4 w-4" />}
    >
      <div className="flex flex-col gap-2.5 min-h-[140px]">
        {/* Search & Filter Toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <form onSubmit={handleSearch} className="flex items-center gap-1.5 flex-1 min-w-[200px] max-w-md">
            <div className="relative flex-1">
              <Search className="h-3 w-3 text-zinc-500 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                value={queryInput}
                onChange={(e) => setQueryInput(e.target.value)}
                placeholder={`Search ${activeSymbol.split('/')[0]} news (RSS${data?.searxngConfigured ? ' + SearXNG' : ''})...`}
                className="w-full rounded border border-zinc-800 bg-zinc-950/80 pl-7 pr-2.5 py-1 text-[11px] text-zinc-200 placeholder:text-zinc-500 focus:outline-none focus:border-zinc-600"
              />
            </div>
            <button
              type="submit"
              disabled={loading}
              className="rounded border border-zinc-800 bg-zinc-900 hover:bg-zinc-800 px-2.5 py-1 text-[10px] font-medium text-zinc-200 transition-colors disabled:opacity-50"
            >
              Search
            </button>
            {activeQuery && (
              <button
                type="button"
                onClick={() => {
                  setQueryInput('')
                  setActiveQuery('')
                  fetchNews(false, '')
                }}
                className="text-[10px] text-zinc-400 hover:text-zinc-200 px-1"
              >
                Clear
              </button>
            )}
          </form>

          <div className="flex items-center gap-1.5">
            {(['ALL', 'BULLISH', 'BEARISH'] as const).map((f) => (
              <button
                key={f}
                onClick={() => setFilter(f)}
                className={cn(
                  'rounded border px-2 py-0.5 text-[10px] font-medium transition-colors',
                  filter === f
                    ? f === 'BULLISH'
                      ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                      : f === 'BEARISH'
                        ? 'border-rose-500/40 bg-rose-500/15 text-rose-300'
                        : 'border-zinc-700 bg-zinc-800 text-zinc-100'
                    : 'border-zinc-800/80 bg-zinc-950/60 text-zinc-400 hover:text-zinc-200',
                )}
              >
                {f === 'ALL' ? `All (${items.length})` : f === 'BULLISH' ? 'Bullish' : 'Bearish'}
              </button>
            ))}

            <button
              onClick={() => fetchNews(true)}
              disabled={loading}
              title="Refresh news feeds"
              className="inline-flex items-center gap-1 rounded border border-zinc-800 bg-zinc-950/70 hover:bg-zinc-800 px-2 py-0.5 text-[10px] text-zinc-300 transition-colors disabled:opacity-50"
            >
              <RefreshCw className={cn('h-3 w-3', loading && 'animate-spin')} />
              Refresh
            </button>
          </div>
        </div>

        {/* Loading / Empty states */}
        {!data && loading && (
          <div className="flex items-center justify-center py-6 text-zinc-500 text-xs gap-2">
            <Loader2 className="h-4 w-4 animate-spin" /> Fetching open-source crypto news feeds...
          </div>
        )}

        {data && filtered.length === 0 && (
          <div className="flex items-center justify-center py-6 text-zinc-500 text-xs">
            No matching articles found for {activeQuery || activeSymbol.split('/')[0]}.
          </div>
        )}

        {/* Clickable Articles List */}
        {filtered.length > 0 && (
          <div className="flex flex-col gap-1.5 max-h-[320px] overflow-y-auto pr-1 custom-scrollbar">
            {filtered.map((item, idx) => {
              const href = item.url || `https://duckduckgo.com/?q=${encodeURIComponent(item.title)}`
              const sentClass =
                item.sentiment === 'BULLISH'
                  ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
                  : item.sentiment === 'BEARISH'
                    ? 'border-rose-500/30 bg-rose-500/10 text-rose-300'
                    : 'border-zinc-700/70 bg-zinc-800/60 text-zinc-400'
              const timeStr = relTime(item.publishedAt)

              return (
                <a
                  key={`${href}-${idx}`}
                  href={href}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="group flex items-start justify-between gap-3 rounded border border-zinc-800/70 bg-zinc-950/50 hover:bg-zinc-800/60 hover:border-zinc-700 transition-colors px-2.5 py-2"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <p className="text-xs text-zinc-200 group-hover:text-white leading-snug line-clamp-2">
                      {item.title}
                    </p>
                    <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
                      <span className="rounded bg-zinc-800/90 px-1.5 py-0.5 text-zinc-300 font-medium">
                        {item.source}
                      </span>
                      <span className={cn('rounded border px-1.5 py-0.5 text-[9px] font-semibold tracking-wide', sentClass)}>
                        {item.sentiment === 'BULLISH' ? 'BULL' : item.sentiment === 'BEARISH' ? 'BEAR' : 'NEUT'}
                      </span>
                      {timeStr && <span className="text-zinc-500 font-mono">{timeStr}</span>}
                    </div>
                  </div>
                  <ExternalLink className="h-3.5 w-3.5 text-zinc-500 group-hover:text-emerald-400 shrink-0 mt-0.5 transition-colors" />
                </a>
              )
            })}
          </div>
        )}

        {/* Source attribution strip */}
        {data && data.sources && (
          <div className="pt-2 border-t border-zinc-800/80 flex flex-wrap items-center justify-between gap-2 text-[9px] text-zinc-500">
            <div className="flex flex-wrap gap-1">
              {data.sources.slice(0, 6).map((s) => (
                <span key={s} className="px-1.5 py-0.5 rounded bg-zinc-900 border border-zinc-800 text-zinc-400">
                  {s.replace(' RSS', '')}
                </span>
              ))}
              {data.sources.length > 6 && (
                <span className="px-1.5 py-0.5 rounded bg-zinc-900 border border-zinc-800 text-zinc-400">
                  +{data.sources.length - 6} more
                </span>
              )}
            </div>
            <span className="font-mono text-zinc-500">
              $0 open-source scraper · click article to visit source
            </span>
          </div>
        )}
      </div>
    </Panel>
  )
}
