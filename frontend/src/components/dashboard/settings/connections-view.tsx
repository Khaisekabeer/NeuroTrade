'use client'

import * as React from 'react'
import {
  Plug,
  ShieldAlert,
  Database,
  Trash2,
  CheckCircle2,
  Plus,
  Loader2,
  BookOpen,
  SlidersHorizontal,
  Server,
  RotateCcw,
  Bell,
  ShieldCheck,
  RefreshCw,
  Send,
} from 'lucide-react'
import { Panel } from '../layout/panel'
import { RiskSettings } from './risk-settings'
import { ManageTickers } from './manage-tickers'
import { DocsView } from './docs-view'
import { ApiMonitor } from './api-monitor'
import { toast } from 'sonner'
import { cn } from '@/lib/utils'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog'

type SettingsTab = 'trading' | 'exchange' | 'docs' | 'system'

interface ExchangeInfo {
  code: string
  name: string
}

interface CredentialRow {
  id: string
  exchange_code: string
  label: string
  environment: string
  key_masked: string
  is_active: boolean
}

interface DbStatus {
  backend: string
  normalForm?: string
  encryption?: string
}

export function ConnectionsView() {
  const [tab, setTab] = React.useState<SettingsTab>('trading')
  const [exchanges, setExchanges] = React.useState<ExchangeInfo[]>([])
  const [credentials, setCredentials] = React.useState<CredentialRow[]>([])
  const [dbInfo, setDbInfo] = React.useState<DbStatus | null>(null)

  const [exchangeCode, setExchangeCode] = React.useState('bitget')
  const [label, setLabel] = React.useState('Bitget Paper/Demo')
  const [environment, setEnvironment] = React.useState<'paper' | 'demo' | 'live'>('paper')
  const [apiKey, setApiKey] = React.useState('')
  const [apiSecret, setApiSecret] = React.useState('')
  const [passphrase, setPassphrase] = React.useState('')
  const [saving, setSaving] = React.useState(false)
  const [resetting, setResetting] = React.useState(false)
  const [safeguards, setSafeguards] = React.useState<any>(null)
  const [tgToken, setTgToken] = React.useState('')
  const [tgChatId, setTgChatId] = React.useState('')
  const [reconciling, setReconciling] = React.useState(false)
  const [testingAlert, setTestingAlert] = React.useState(false)

  async function refreshSafeguards() {
    try {
      const res = await fetch('/api/safeguards', { cache: 'no-store' })
      const data = await res.json()
      if (data && !data.error) {
        setSafeguards(data)
        if (data?.alerts?.telegramChatId && !tgChatId) {
          setTgChatId(data.alerts.telegramChatId)
        }
      }
    } catch {
      // ignore
    }
  }

  async function refresh() {
    try {
      const res = await fetch('/api/connections', { cache: 'no-store' })
      const data = await res.json()
      setExchanges(data?.exchanges || [])
      setCredentials(data?.credentials || [])
      setDbInfo(data?.db || null)
    } catch {
      // ignore
    }
  }

  React.useEffect(() => {
    refresh()
    refreshSafeguards()
  }, [])

  async function addConnection(e: React.FormEvent) {
    e.preventDefault()
    setSaving(true)
    try {
      const res = await fetch('/api/connections', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          exchange_code: exchangeCode,
          label,
          environment,
          api_key: apiKey,
          api_secret: apiSecret,
          passphrase,
          activate: true,
        }),
      })
      const data = await res.json()
      if (data?.ok) {
        toast.success(`Connected ${label}`, { description: 'Encrypted at rest (Fernet AES)' })
        setApiKey('')
        setApiSecret('')
        setPassphrase('')
        refresh()
      } else {
        toast.error('Failed to save connection', { description: data?.error })
      }
    } finally {
      setSaving(false)
    }
  }

  async function activate(id: string) {
    await fetch('/api/connections', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'activate', id }),
    })
    toast.success('Switched active exchange profile')
    refresh()
  }

  async function remove(id: string) {
    await fetch(`/api/connections?id=${encodeURIComponent(id)}`, { method: 'DELETE' })
    toast.success('Connection removed')
    refresh()
  }

  async function saveTelegramAlerts(e: React.FormEvent) {
    e.preventDefault()
    const res = await fetch('/api/safeguards', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        action: 'alertsConfig',
        telegramBotToken: tgToken || undefined,
        telegramChatId: tgChatId || undefined,
      }),
    })
    const data = await res.json().catch(() => ({}))
    if (data?.ok) {
      toast.success('Telegram alerts updated', {
        description: data.telegramConfigured ? 'Connected for this session (add to backend/.env to persist)' : 'Saved',
      })
      setTgToken('')
      refreshSafeguards()
    } else {
      toast.error('Failed to update alerts')
    }
  }

  async function sendTestTelegram() {
    setTestingAlert(true)
    try {
      const res = await fetch('/api/safeguards', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'alertsTest' }),
      })
      const data = await res.json().catch(() => ({}))
      if (data?.ok && data?.delivered?.length) {
        toast.success('Test alert sent!', { description: `Delivered via ${data.delivered.join(', ')}` })
      } else {
        toast.error('Alert delivery failed', { description: data?.error || data?.errors?.[0] || 'Check token & chat ID' })
      }
      refreshSafeguards()
    } finally {
      setTestingAlert(false)
    }
  }

  async function runReconcile() {
    setReconciling(true)
    try {
      const res = await fetch('/api/safeguards', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'reconcile' }),
      })
      const data = await res.json().catch(() => ({}))
      if (data?.ok) {
        toast.success('Reconciliation clean', { description: `Mode: ${data.mode}` })
      } else {
        toast.error(`Reconciliation found ${data?.issues?.length ?? 1} issue(s)`, {
          description: data?.issues?.[0]?.detail || 'Check System safeguards',
        })
      }
      refreshSafeguards()
    } finally {
      setReconciling(false)
    }
  }

  async function resetPaperAccount() {
    setResetting(true)
    try {
      const res = await fetch('/api/reset', { method: 'POST' })
      const data = await res.json().catch(() => ({}))
      if (data?.ok) toast.success('Paper account reset to $100,000')
    } finally {
      setResetting(false)
    }
  }

  const tabs: { id: SettingsTab; label: string; icon: React.ReactNode }[] = [
    { id: 'trading', label: 'Trading & Risk', icon: <SlidersHorizontal className="h-3.5 w-3.5" /> },
    { id: 'exchange', label: 'Exchange', icon: <Plug className="h-3.5 w-3.5" /> },
    { id: 'docs', label: 'Docs', icon: <BookOpen className="h-3.5 w-3.5" /> },
    { id: 'system', label: 'System', icon: <Server className="h-3.5 w-3.5" /> },
  ]

  return (
    <div className="space-y-4">
      {/* Clean 4-Tab Settings Navigation */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-800/90 pb-2.5">
        <div className="inline-flex items-center gap-1 rounded-lg border border-zinc-800 bg-zinc-900/80 p-1">
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setTab(t.id)}
              className={cn(
                'inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors',
                tab === t.id
                  ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
                  : 'text-zinc-400 hover:text-zinc-100',
              )}
            >
              {t.icon}
              {t.label}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-2 text-xs text-zinc-400">
          <Database className="h-3.5 w-3.5 text-emerald-400" />
          <span className="font-semibold text-zinc-200">
            {dbInfo?.backend === 'supabase' ? 'Supabase Cloud' : 'Local SQLite'}
          </span>
        </div>
      </div>

      {/* Tab 1: Trading & Risk (Clean 2-column layout) */}
      {tab === 'trading' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          <div className="lg:col-span-7">
            <RiskSettings />
          </div>
          <div className="lg:col-span-5">
            <ManageTickers />
          </div>
        </div>
      )}

      {/* Tab 2: Exchange Connections */}
      {tab === 'exchange' && (
        <div className="max-w-4xl">
          <Panel
            title="Exchange API Keys"
            subtitle="Trade-only credentials encrypted with Fernet AES"
            icon={<Plug className="h-4 w-4" />}
          >
            <div className="mb-3 rounded border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs text-amber-200/90 flex items-start gap-2">
              <ShieldAlert className="h-4 w-4 text-amber-400 shrink-0 mt-0.5" />
              <span>
                Use <strong>Trade-Only API Keys</strong> (withdrawals disabled). Never enter a wallet seed phrase.
              </span>
            </div>

            <form onSubmit={addConnection} className="space-y-3">
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                <div>
                  <label className="text-[11px] text-zinc-400 block mb-1">Exchange</label>
                  <select
                    value={exchangeCode}
                    onChange={(e) => setExchangeCode(e.target.value)}
                    className="w-full rounded border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-100"
                  >
                    {(exchanges.length
                      ? exchanges
                      : [
                          { code: 'bitget', name: 'Bitget Exchange' },
                          { code: 'binance', name: 'Binance Exchange' },
                          { code: 'bybit', name: 'Bybit Exchange' },
                          { code: 'zerodha', name: 'Zerodha Kite (NSE)' },
                        ]
                    ).map((ex) => (
                      <option key={ex.code} value={ex.code}>
                        {ex.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="text-[11px] text-zinc-400 block mb-1">Label</label>
                  <input
                    value={label}
                    onChange={(e) => setLabel(e.target.value)}
                    className="w-full rounded border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-100"
                  />
                </div>
                <div>
                  <label className="text-[11px] text-zinc-400 block mb-1">Mode</label>
                  <select
                    value={environment}
                    onChange={(e) => setEnvironment(e.target.value as any)}
                    className="w-full rounded border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-100"
                  >
                    <option value="paper">Paper (Safe)</option>
                    <option value="demo">Testnet / Demo</option>
                    <option value="live">Live (Real Funds)</option>
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                <div>
                  <label className="text-[11px] text-zinc-400 block mb-1">API Key</label>
                  <input
                    type="password"
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    placeholder="Optional for paper"
                    className="w-full rounded border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs font-mono text-zinc-100"
                  />
                </div>
                <div>
                  <label className="text-[11px] text-zinc-400 block mb-1">API Secret</label>
                  <input
                    type="password"
                    value={apiSecret}
                    onChange={(e) => setApiSecret(e.target.value)}
                    placeholder="Encrypted at rest"
                    className="w-full rounded border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs font-mono text-zinc-100"
                  />
                </div>
                <div>
                  <label className="text-[11px] text-zinc-400 block mb-1">Passphrase</label>
                  <input
                    type="password"
                    value={passphrase}
                    onChange={(e) => setPassphrase(e.target.value)}
                    placeholder="Bitget / OKX"
                    className="w-full rounded border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs font-mono text-zinc-100"
                  />
                </div>
              </div>

              <button
                type="submit"
                disabled={saving}
                className="inline-flex items-center gap-1.5 rounded bg-emerald-600 hover:bg-emerald-500 px-3.5 py-2 text-xs font-semibold text-white"
              >
                {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
                Save Connection
              </button>
            </form>

            {credentials.length > 0 && (
              <div className="mt-4 pt-3 border-t border-zinc-800 space-y-2">
                <div className="text-[11px] uppercase tracking-wider text-zinc-400">Saved Profiles</div>
                {credentials.map((c) => (
                  <div
                    key={c.id}
                    className={cn(
                      'flex items-center justify-between rounded border px-3 py-2 text-xs',
                      c.is_active ? 'border-emerald-500/50 bg-emerald-500/10' : 'border-zinc-800 bg-zinc-950',
                    )}
                  >
                    <div>
                      <div className="font-semibold text-zinc-100 flex items-center gap-2">
                        {c.label}
                        <span className="text-[10px] uppercase px-1.5 py-0.5 rounded bg-zinc-800 text-zinc-300">
                          {c.exchange_code}
                        </span>
                      </div>
                      <div className="text-[11px] font-mono text-zinc-400">{c.key_masked}</div>
                    </div>
                    <div className="flex items-center gap-2">
                      {c.is_active ? (
                        <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-emerald-400">
                          <CheckCircle2 className="h-3.5 w-3.5" /> Active
                        </span>
                      ) : (
                        <button
                          onClick={() => activate(c.id)}
                          className="rounded border border-zinc-700 px-2 py-1 text-[11px] text-zinc-300 hover:border-emerald-500/50"
                        >
                          Activate
                        </button>
                      )}
                      <button onClick={() => remove(c.id)} className="text-zinc-400 hover:text-rose-400 p-1">
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Panel>
        </div>
      )}

      {/* Tab 3: Plain-English Docs & Playbook */}
      {tab === 'docs' && <DocsView />}

      {/* Tab 4: System (Safeguards, Telegram Alerts, Account Reset + Developer API Log) */}
      {tab === 'system' && (
        <div className="space-y-4">
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
            <div className="lg:col-span-6">
              <Panel
                title="Fail-Closed Operational Safeguards"
                subtitle="Live Tier-1 risk & reconciliation status"
                icon={<ShieldCheck className="h-4 w-4" />}
                actions={
                  <button
                    onClick={runReconcile}
                    disabled={reconciling}
                    className="inline-flex items-center gap-1 rounded border border-zinc-700 bg-zinc-900 hover:border-emerald-500/40 px-2 py-1 text-[11px] text-zinc-200"
                  >
                    <RefreshCw className={cn('h-3 w-3', reconciling && 'animate-spin')} />
                    Reconcile Now
                  </button>
                }
              >
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <div className="rounded border border-zinc-800 bg-zinc-950/70 p-2.5">
                    <div className="text-[10px] uppercase text-zinc-500">Kill Switch</div>
                    <div className={cn('font-semibold mt-0.5', safeguards?.killSwitch?.active ? 'text-rose-400' : 'text-emerald-400')}>
                      {safeguards?.killSwitch?.active ? 'ENGAGED (HALTED)' : 'Armed (Normal)'}
                    </div>
                  </div>
                  <div className="rounded border border-zinc-800 bg-zinc-950/70 p-2.5">
                    <div className="text-[10px] uppercase text-zinc-500">Daily Loss Guard</div>
                    <div className={cn('font-semibold font-mono mt-0.5', safeguards?.dailyLoss?.ok === false ? 'text-rose-400' : 'text-emerald-400')}>
                      -{((safeguards?.dailyLoss?.lossPct ?? 0) * 100).toFixed(2)}% / -{((safeguards?.dailyLoss?.limitPct ?? 0.05) * 100).toFixed(0)}%
                    </div>
                  </div>
                  <div className="rounded border border-zinc-800 bg-zinc-950/70 p-2.5">
                    <div className="text-[10px] uppercase text-zinc-500">Connectivity</div>
                    <div className={cn('font-semibold mt-0.5', safeguards?.connectivity?.ok === false ? 'text-rose-400' : 'text-emerald-400')}>
                      {safeguards?.connectivity?.ok === false ? 'Degraded (Paused)' : 'Healthy'}
                    </div>
                  </div>
                  <div className="rounded border border-zinc-800 bg-zinc-950/70 p-2.5">
                    <div className="text-[10px] uppercase text-zinc-500">Reconciliation</div>
                    <div className={cn('font-semibold mt-0.5', safeguards?.reconciliation?.ok === false ? 'text-rose-400' : 'text-emerald-400')}>
                      {safeguards?.reconciliation?.ok === false
                        ? `${safeguards.reconciliation.issues?.length ?? 1} Issue(s)`
                        : 'Synced'}
                    </div>
                  </div>
                </div>
              </Panel>
            </div>

            <div className="lg:col-span-6">
              <Panel
                title="Telegram Operational Alerts"
                subtitle={safeguards?.alerts?.telegramConfigured ? 'Connected — live fill, SL/TP & halt alerts' : 'Not configured yet'}
                icon={<Bell className="h-4 w-4" />}
              >
                <form onSubmit={saveTelegramAlerts} className="space-y-2.5">
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    <div>
                      <label className="text-[10px] uppercase text-zinc-500 block mb-1">Bot Token (@BotFather)</label>
                      <input
                        type="password"
                        value={tgToken}
                        onChange={(e) => setTgToken(e.target.value)}
                        placeholder={safeguards?.alerts?.telegramConfigured ? '•••••••• (already set)' : '123456:ABC-DEF...'}
                        className="w-full rounded border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs font-mono text-zinc-100"
                      />
                    </div>
                    <div>
                      <label className="text-[10px] uppercase text-zinc-500 block mb-1">Chat ID (@userinfobot)</label>
                      <input
                        value={tgChatId}
                        onChange={(e) => setTgChatId(e.target.value)}
                        placeholder="e.g. 987654321"
                        className="w-full rounded border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs font-mono text-zinc-100"
                      />
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="submit"
                      className="rounded bg-emerald-600 hover:bg-emerald-500 px-3 py-1.5 text-xs font-semibold text-white"
                    >
                      Save Telegram
                    </button>
                    <button
                      type="button"
                      onClick={sendTestTelegram}
                      disabled={testingAlert}
                      className="inline-flex items-center gap-1.5 rounded border border-zinc-700 bg-zinc-900 hover:border-emerald-500/40 px-3 py-1.5 text-xs text-zinc-200"
                    >
                      {testingAlert ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5 text-emerald-400" />}
                      Send Test Alert
                    </button>
                  </div>
                </form>
              </Panel>
            </div>
          </div>

          <Panel title="Paper Account & Database" subtitle="Reset simulation or inspect persistence">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="space-y-1 text-xs">
                <div className="text-zinc-200 font-semibold">
                  Database: {dbInfo?.backend === 'supabase' ? 'Supabase PostgreSQL + Local WAL' : 'Local SQLite WAL'}
                </div>
                <div className="text-zinc-400">
                  Schema: {dbInfo?.normalForm || '3NF'} · Encryption: {dbInfo?.encryption || 'Fernet AES'}
                </div>
              </div>

              <AlertDialog>
                <AlertDialogTrigger asChild>
                  <button
                    disabled={resetting}
                    className="inline-flex items-center gap-1.5 rounded border border-rose-500/40 bg-rose-500/10 hover:bg-rose-500/20 px-3 py-1.5 text-xs font-semibold text-rose-300"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    Reset Paper Account ($100,000)
                  </button>
                </AlertDialogTrigger>
                <AlertDialogContent className="bg-zinc-900 border-zinc-800">
                  <AlertDialogHeader>
                    <AlertDialogTitle className="text-zinc-100">Reset paper account?</AlertDialogTitle>
                    <AlertDialogDescription className="text-zinc-400">
                      Closes all positions, clears order ledger &amp; history, and restores balance to $100,000.
                    </AlertDialogDescription>
                  </AlertDialogHeader>
                  <AlertDialogFooter>
                    <AlertDialogCancel className="bg-zinc-800 border-zinc-700 text-zinc-200">Cancel</AlertDialogCancel>
                    <AlertDialogAction onClick={resetPaperAccount} className="bg-rose-600 hover:bg-rose-700 text-white">
                      Reset Account
                    </AlertDialogAction>
                  </AlertDialogFooter>
                </AlertDialogContent>
              </AlertDialog>
            </div>
          </Panel>

          <ApiMonitor />
        </div>
      )}
    </div>
  )
}
