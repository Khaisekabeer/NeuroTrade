'use client'

import * as React from 'react'
import { Toaster as SonnerToaster } from 'sonner'
import { DashboardHydrator } from '@/components/dashboard/layout/hydrator'
import { Header, type WorkspaceTab } from '@/components/dashboard/layout/header'
import { Footer } from '@/components/dashboard/layout/footer'
import { SymbolTabs } from '@/components/dashboard/trade/symbol-tabs'
import { TradingViewChart } from '@/components/dashboard/trade/trading-view-chart'
import { NewsPanel } from '@/components/dashboard/trade/news-panel'
import { PositionsTable } from '@/components/dashboard/trade/positions-table'
import { TradeHistory } from '@/components/dashboard/trade/trade-history'
import { DeliberationLog } from '@/components/dashboard/trade/deliberation-log'
import { ManualControl } from '@/components/dashboard/trade/manual-control'
import { TerminalAIPanel } from '@/components/dashboard/trade/terminal-ai-panel'
import { PortfolioOptimizerView } from '@/components/dashboard/portfolio/portfolio-optimizer-view'
import { StrategyStudioView } from '@/components/dashboard/strategies/strategy-studio-view'
import { ConnectionsView } from '@/components/dashboard/settings/connections-view'
import { MLExplainView } from '@/components/dashboard/ml/ml-explain-view'
import { useDashboard } from '@/lib/dashboard-store'
import { cn } from '@/lib/utils'

type BottomTab = 'positions' | 'trades' | 'deliberation' | 'news'

export default function Home() {
  const [workspace, setWorkspace] = React.useState<WorkspaceTab>('terminal')
  const [bottomTab, setBottomTab] = React.useState<BottomTab>('positions')
  const openPosCount = useDashboard((s) => s.portfolio?.positions?.length ?? 0)
  const tradesCount = useDashboard((s) => s.trades.length)

  const bottomTabs: { id: BottomTab; label: string }[] = [
    { id: 'positions', label: `Positions (${openPosCount})` },
    { id: 'trades', label: `History (${tradesCount})` },
    { id: 'deliberation', label: 'AI Activity' },
    { id: 'news', label: 'News' },
  ]

  return (
    <div className="bg-zinc-950 text-zinc-100 min-h-screen flex flex-col">
      <SonnerToaster
        theme="dark"
        position="bottom-right"
        toastOptions={{
          style: {
            background: '#18181b',
            border: '1px solid #27272a',
            color: '#fafafa',
          },
        }}
      />
      <DashboardHydrator />
      <Header workspace={workspace} onWorkspaceChange={setWorkspace} />

      {(workspace === 'terminal' || workspace === 'ml') && <SymbolTabs />}

      <main className="flex-1 mx-auto w-full max-w-[1920px] p-2.5 sm:p-3">
        {workspace === 'terminal' && (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-2.5">
            {/* Left/Center: TradingView Chart + Clean 4-Tab Blotter */}
            <div className="lg:col-span-9 flex flex-col gap-2.5">
              <TradingViewChart />

              <div className="rounded-lg border border-zinc-800/90 bg-zinc-900/80 overflow-hidden">
                <div className="flex items-center gap-1 border-b border-zinc-800/90 px-2 bg-zinc-950/70 overflow-x-auto">
                  {bottomTabs.map((t) => {
                    const active = bottomTab === t.id
                    return (
                      <button
                        key={t.id}
                        onClick={() => setBottomTab(t.id)}
                        className={cn(
                          'relative px-3.5 py-2.5 text-xs font-medium transition-colors whitespace-nowrap',
                          active ? 'text-zinc-50 font-semibold' : 'text-zinc-400 hover:text-zinc-100',
                        )}
                      >
                        {t.label}
                        {active && <span className="absolute bottom-0 left-2 right-2 h-[2px] bg-emerald-400" />}
                      </button>
                    )
                  })}
                </div>
                <div className="[&>section]:border-0 [&>section]:rounded-none [&>section>header]:hidden">
                  {bottomTab === 'positions' && <PositionsTable />}
                  {bottomTab === 'trades' && <TradeHistory />}
                  {bottomTab === 'deliberation' && <DeliberationLog />}
                  {bottomTab === 'news' && <NewsPanel />}
                </div>
              </div>
            </div>

            {/* Right Rail: Clean Order Ticket + Compact AI Signal */}
            <div className="lg:col-span-3 flex flex-col gap-2.5">
              <ManualControl />
              <TerminalAIPanel />
            </div>
          </div>
        )}

        {workspace === 'portfolio' && <PortfolioOptimizerView />}
        {workspace === 'strategies' && <StrategyStudioView />}
        {workspace === 'ml' && <MLExplainView />}
        {workspace === 'connections' && <ConnectionsView />}
      </main>

      <Footer />
    </div>
  )
}
