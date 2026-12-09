'use client'

// DashboardHydrator — invisible client component that runs staggered REST polling
// against the Next.js proxy routes (which forward to the Python FastAPI core on :8000)
// and hydrates the Zustand store. Render once near the top of the page.

import * as React from 'react'
import { useDashboard } from '@/lib/dashboard-store'
import type { PortfolioSnapshot, MLPrediction, EngineStatus } from '@/lib/dashboard-store'
import type {
  OrchestratorDecision,
  AgentOutput,
  Trade,
  RiskSettings,
} from '@/lib/types'

async function getJson<T>(url: string): Promise<T | null> {
  try {
    const res = await fetch(url, { cache: 'no-store' })
    if (!res.ok) return null
    return (await res.json()) as T
  } catch {
    return null
  }
}

export function DashboardHydrator() {
  React.useEffect(() => {
    let mounted = true

    const fetchPortfolio = async () => {
      const p = await getJson<PortfolioSnapshot>('/api/portfolio')
      if (mounted && p) useDashboard.getState().setPortfolio(p)
    }
    const fetchTrades = async () => {
      const t = await getJson<Trade[]>('/api/trades?limit=50')
      if (mounted && t) useDashboard.getState().setTrades(t)
    }
    const fetchDecisions = async () => {
      const d = await getJson<OrchestratorDecision[]>('/api/decisions?limit=30')
      if (mounted && d) useDashboard.getState().setDecisions(d)
    }
    const fetchAgentsFor = async (symbol: string) => {
      const a = await getJson<AgentOutput[]>(`/api/agents?symbol=${encodeURIComponent(symbol)}&limit=20`)
      if (mounted && a) useDashboard.getState().setAgents(symbol, a)
    }
    const fetchMLFor = async (symbol: string) => {
      const m = await getJson<MLPrediction>(`/api/ml?symbol=${encodeURIComponent(symbol)}`)
      if (mounted && m) useDashboard.getState().setML(symbol, m)
    }
    const fetchRisk = async () => {
      const r = await getJson<RiskSettings>('/api/risk')
      if (mounted && r) useDashboard.getState().setRisk(r)
    }
    const fetchStatus = async () => {
      const s = await getJson<EngineStatus>('/api/status')
      if (mounted && s) {
        useDashboard.getState().setStatus(s)
        useDashboard.getState().setWsConnected(Boolean(s.connected))
      } else if (mounted) {
        useDashboard.getState().setWsConnected(false)
      }
    }
    const fetchBitgetStatus = async () => {
      const s = await getJson<any>('/api/bitget?action=status')
      if (mounted && s) useDashboard.getState().setBitgetStatus(s)
    }
    const fetchTicks = async () => {
      const t = await getJson<
        Array<{
          symbol: string
          price: number
          ts: number
          bid: number
          ask: number
          volume24h: number
          change24h: number
        }>
      >('/api/ticks')
      if (mounted && t) {
        for (const tk of t) {
          useDashboard.getState().applyTick({
            symbol: tk.symbol,
            price: tk.price,
            ts: tk.ts,
            bid: tk.bid,
            ask: tk.ask,
            volume24h: tk.volume24h,
            change24h: tk.change24h,
          })
        }
      }
    }

    const fetchDynamicSymbols = async () => {
      const res = await fetch('/api/symbols', { cache: 'no-store' }).catch(() => null)
      if (!res || !res.ok) return []
      const data = await res.json().catch(() => ({}))
      const syms: string[] = (data?.symbols || []).map((s: any) => s.symbol)
      if (syms.length > 0 && !useDashboard.getState().activeSymbol) {
        useDashboard.getState().setActiveSymbol(syms[0])
      }
      syms.forEach((s) => {
        fetchAgentsFor(s)
        fetchMLFor(s)
      })
      return syms
    }

    // Initial staggered hydration
    fetchStatus()
    fetchPortfolio()
    const t1 = setTimeout(() => fetchTicks(), 150)
    const t2 = setTimeout(() => fetchTrades(), 250)
    const t3 = setTimeout(() => fetchDecisions(), 350)
    const t4 = setTimeout(() => fetchRisk(), 450)
    const t5 = setTimeout(() => fetchBitgetStatus(), 600)
    const t6 = setTimeout(() => fetchDynamicSymbols(), 750)

    // Periodic refresh loops
    const ivTicks = setInterval(fetchTicks, 3000)
    const ivPortfolio = setInterval(fetchPortfolio, 4000)
    const ivDecisions = setInterval(fetchDecisions, 4000)
    const ivStatus = setInterval(fetchStatus, 4000)
    const ivTrades = setInterval(fetchTrades, 5000)
    const ivRisk = setInterval(fetchRisk, 8000)
    const ivBitget = setInterval(fetchBitgetStatus, 15000)
    const ivAgents = setInterval(() => {
      const syms = Object.keys(useDashboard.getState().ticks)
      syms.forEach((s) => fetchAgentsFor(s))
    }, 5000)
    const ivML = setInterval(() => {
      const syms = Object.keys(useDashboard.getState().ticks)
      syms.forEach((s) => fetchMLFor(s))
    }, 8000)
    const ivSymbols = setInterval(() => fetchDynamicSymbols(), 15000)

    return () => {
      mounted = false
      clearTimeout(t1)
      clearTimeout(t2)
      clearTimeout(t3)
      clearTimeout(t4)
      clearTimeout(t5)
      clearTimeout(t6)
      clearInterval(ivTicks)
      clearInterval(ivPortfolio)
      clearInterval(ivDecisions)
      clearInterval(ivStatus)
      clearInterval(ivTrades)
      clearInterval(ivRisk)
      clearInterval(ivBitget)
      clearInterval(ivAgents)
      clearInterval(ivML)
      clearInterval(ivSymbols)
    }
  }, [])

  return null
}
