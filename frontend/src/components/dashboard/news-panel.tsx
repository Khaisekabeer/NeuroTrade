'use client'

import * as React from 'react'
import { Newspaper, Loader2, Link2 } from 'lucide-react'
import { Panel } from './panel'
import { useDashboard } from '@/lib/dashboard-store'

interface NewsResponse {
  symbol: string
  headlines: string[]
  count: number
  cachedAt: number
  sources: string[]
}

export function NewsPanel() {
  const activeSymbol = useDashboard((s) => s.activeSymbol)
  const [data, setData] = React.useState<NewsResponse | null>(null)
  const [loading, setLoading] = React.useState(false)

  const fetchNews = React.useCallback(async (force = false) => {
    if (!activeSymbol) return
    setLoading(true)
    try {
      const url = force ? `/api/news?symbol=${activeSymbol}&refresh=true` : `/api/news?symbol=${activeSymbol}`
      const res = await fetch(url)
      if (res.ok) {
        const json = await res.json()
        setData(json)
      }
    } catch (e) {
      console.error('Failed to fetch news', e)
    } finally {
      setLoading(false)
    }
  }, [activeSymbol])

  // Fetch news when active symbol changes
  React.useEffect(() => {
    fetchNews()
  }, [fetchNews])

  // Auto-refresh news every 2 minutes
  React.useEffect(() => {
    const iv = setInterval(() => fetchNews(), 120000)
    return () => clearInterval(iv)
  }, [fetchNews])

  const headlines = data?.headlines ?? []

  return (
    <Panel
      title="Live Market News"
      subtitle={`${activeSymbol} · 8-source web scraper`}
      icon={<Newspaper className="h-4 w-4" />}
      actions={
        <button
          onClick={() => fetchNews(true)}
          disabled={loading}
          className="text-[10px] uppercase font-bold tracking-wider text-zinc-400 hover:text-zinc-200 transition-colors disabled:opacity-50 flex items-center gap-1"
        >
          {loading && <Loader2 className="h-3 w-3 animate-spin" />}
          Refresh
        </button>
      }
    >
      <div className="flex flex-col gap-2 min-h-[120px]">
        {!data && loading && (
          <div className="flex items-center justify-center py-6 text-zinc-500 text-xs gap-2">
            <Loader2 className="h-4 w-4 animate-spin" /> Scraping 8 news sources...
          </div>
        )}
        
        {data && headlines.length === 0 && (
          <div className="flex items-center justify-center py-6 text-zinc-500 text-xs">
            No recent news headlines found for {activeSymbol.split('/')[0]}.
          </div>
        )}

        {headlines.length > 0 && (
          <div className="flex flex-col gap-1.5 max-h-[300px] overflow-y-auto pr-1 custom-scrollbar">
            {headlines.map((headline, idx) => (
              <div
                key={idx}
                className="flex items-start gap-2 rounded bg-zinc-800/30 hover:bg-zinc-800/60 transition-colors p-2 text-xs text-zinc-300 leading-snug"
              >
                <Link2 className="h-3 w-3 text-zinc-500 shrink-0 mt-0.5" />
                <span className="line-clamp-2">{headline}</span>
              </div>
            ))}
          </div>
        )}
        
        {data && data.sources && (
          <div className="mt-2 pt-2 border-t border-zinc-800 flex flex-wrap gap-1">
            {data.sources.slice(0, 5).map(s => (
              <span key={s} className="px-1.5 py-0.5 rounded-sm bg-zinc-800 text-[9px] text-zinc-400">
                {s.split(' ')[0]}
              </span>
            ))}
            <span className="px-1.5 py-0.5 rounded-sm bg-zinc-800 text-[9px] text-zinc-400">+{data.sources.length - 5} more</span>
          </div>
        )}
      </div>
    </Panel>
  )
}
