'use client'

import * as React from 'react'
import Link from 'next/link'
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Check,
  ChevronRight,
  Copy,
  ExternalLink,
  FileEdit,
  Info,
  Lightbulb,
  Menu,
  Search,
  ShieldAlert,
  AlertTriangle,
  X,
  Compass,
  CandlestickChart,
  Brain,
  PieChart,
  Server,
} from 'lucide-react'
import {
  DOC_CATEGORIES,
  DOC_PAGES,
  type DocBlock,
  type DocCategory,
  type DocPage,
  type HttpMethod,
} from '@/lib/platform-docs'
import { DocsView } from '@/components/dashboard/settings/docs-view'
import { cn } from '@/lib/utils'

const CATEGORY_ICONS: Record<DocCategory, React.ReactNode> = {
  'Getting Started': <Compass className="h-3.5 w-3.5" />,
  'Trading Terminal & Execution': <CandlestickChart className="h-3.5 w-3.5" />,
  'AI & Machine Learning': <Brain className="h-3.5 w-3.5" />,
  'Portfolio & Strategy Tools': <PieChart className="h-3.5 w-3.5" />,
  'Operations & API': <Server className="h-3.5 w-3.5" />,
}

function MethodBadge({ method }: { method: HttpMethod }) {
  const cls =
    method === 'GET'
      ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
      : method === 'POST'
        ? 'border-sky-500/35 bg-sky-500/15 text-sky-300'
        : method === 'DELETE'
          ? 'border-rose-500/35 bg-rose-500/15 text-rose-300'
          : 'border-amber-500/35 bg-amber-500/15 text-amber-300'
  return (
    <span
      className={cn(
        'inline-flex items-center justify-center rounded border px-1.5 py-0.5 font-mono text-[10px] font-bold tracking-wider min-w-[50px]',
        cls,
      )}
    >
      {method}
    </span>
  )
}

function CodeBlock({
  code,
  language,
  filename,
}: {
  code: string
  language: string
  filename?: string
}) {
  const [copied, setCopied] = React.useState(false)

  async function onCopy() {
    try {
      await navigator.clipboard.writeText(code)
      setCopied(true)
      setTimeout(() => setCopied(false), 1800)
    } catch {
      // ignore clipboard errors
    }
  }

  return (
    <div className="rounded-lg border border-zinc-800 bg-zinc-950 overflow-hidden">
      <div className="flex items-center justify-between border-b border-zinc-800/90 bg-zinc-900/70 px-3.5 py-1.5 text-[11px]">
        <div className="flex items-center gap-2 text-zinc-400 font-mono">
          <span className="text-emerald-400/90 uppercase text-[10px] font-semibold">{language}</span>
          {filename && <span className="text-zinc-500">· {filename}</span>}
        </div>
        <button
          type="button"
          onClick={onCopy}
          className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100 transition-colors"
        >
          {copied ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
          {copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <pre className="p-3.5 overflow-x-auto text-[12.5px] leading-relaxed font-mono text-zinc-200">
        <code>{code}</code>
      </pre>
    </div>
  )
}

function RenderBlock({ block }: { block: DocBlock }) {
  switch (block.type) {
    case 'paragraph':
      return <p className="text-[14px] leading-7 text-zinc-300">{block.text}</p>

    case 'bullets':
      return (
        <ul className="space-y-2.5 text-[14px] leading-6 text-zinc-300">
          {block.items.map((item, idx) => (
            <li key={idx} className="flex items-start gap-2.5">
              <span className="mt-2 h-1.5 w-1.5 rounded-full bg-emerald-400 shrink-0" />
              <span>
                {item.title && <strong className="font-semibold text-zinc-100">{item.title}: </strong>}
                {item.text}
              </span>
            </li>
          ))}
        </ul>
      )

    case 'steps':
      return (
        <ol className="space-y-4">
          {block.items.map((step, idx) => (
            <li key={idx} className="relative pl-9">
              <span className="absolute left-0 top-0.5 flex h-6 w-6 items-center justify-center rounded-full border border-emerald-500/40 bg-emerald-500/15 font-mono text-xs font-bold text-emerald-300">
                {idx + 1}
              </span>
              <div className="space-y-2">
                <div className="text-[14px] font-semibold text-zinc-100">{step.title}</div>
                <p className="text-[13.5px] leading-relaxed text-zinc-400">{step.text}</p>
                {step.code && <CodeBlock code={step.code} language="bash" />}
              </div>
            </li>
          ))}
        </ol>
      )

    case 'callout': {
      const styles = {
        info: {
          wrap: 'border-sky-500/35 bg-sky-500/5 text-sky-100',
          title: 'text-sky-300',
          icon: <Info className="h-4 w-4 text-sky-400 shrink-0 mt-0.5" />,
        },
        tip: {
          wrap: 'border-emerald-500/35 bg-emerald-500/5 text-emerald-100',
          title: 'text-emerald-300',
          icon: <Lightbulb className="h-4 w-4 text-emerald-400 shrink-0 mt-0.5" />,
        },
        warning: {
          wrap: 'border-amber-500/35 bg-amber-500/5 text-amber-100',
          title: 'text-amber-300',
          icon: <AlertTriangle className="h-4 w-4 text-amber-400 shrink-0 mt-0.5" />,
        },
        danger: {
          wrap: 'border-rose-500/40 bg-rose-500/5 text-rose-100',
          title: 'text-rose-300',
          icon: <ShieldAlert className="h-4 w-4 text-rose-400 shrink-0 mt-0.5" />,
        },
      }[block.kind]

      return (
        <div className={cn('rounded-lg border px-4 py-3 flex items-start gap-3', styles.wrap)}>
          {styles.icon}
          <div className="space-y-1 text-[13.5px] leading-relaxed">
            <div className={cn('font-semibold', styles.title)}>{block.title}</div>
            <div className="text-zinc-300">{block.text}</div>
          </div>
        </div>
      )
    }

    case 'code':
      return <CodeBlock code={block.code} language={block.language} filename={block.filename} />

    case 'table':
      return (
        <div className="overflow-x-auto rounded-lg border border-zinc-800 bg-zinc-950/60">
          <table className="w-full text-[13px] border-collapse">
            <thead className="bg-zinc-900/90 text-zinc-300 border-b border-zinc-800">
              <tr>
                {block.headers.map((h) => (
                  <th key={h} className="text-left font-semibold px-3.5 py-2.5 text-xs uppercase tracking-wider text-zinc-400">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {block.rows.map((row, ri) => (
                <tr key={ri} className="border-t border-zinc-800/70 hover:bg-zinc-900/40">
                  {row.map((cell, ci) => (
                    <td
                      key={ci}
                      className={cn(
                        'px-3.5 py-2.5 align-top leading-relaxed',
                        ci === 0 ? 'font-mono text-[12px] font-semibold text-emerald-300 whitespace-nowrap' : 'text-zinc-300',
                      )}
                    >
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )

    case 'endpoints':
      return (
        <div className="divide-y divide-zinc-800/80 rounded-lg border border-zinc-800 bg-zinc-950/60 overflow-hidden">
          {block.items.map((ep, idx) => (
            <div key={idx} className="px-3.5 py-3 flex flex-col sm:flex-row sm:items-start justify-between gap-2 hover:bg-zinc-900/40">
              <div className="space-y-1 min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <MethodBadge method={ep.method} />
                  <code className="font-mono text-[13px] font-semibold text-zinc-100">{ep.path}</code>
                </div>
                <p className="text-[13px] text-zinc-400 leading-relaxed">{ep.summary}</p>
                {ep.params && (
                  <div className="text-[11px] font-mono text-zinc-500">
                    Params: <span className="text-zinc-300">{ep.params}</span>
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>
      )

    case 'cards':
      return (
        <div
          className={cn(
            'grid grid-cols-1 gap-3',
            block.columns === 3 ? 'md:grid-cols-3' : 'md:grid-cols-2',
          )}
        >
          {block.items.map((card, idx) => (
            <div
              key={idx}
              className="rounded-lg border border-zinc-800 bg-zinc-900/50 p-4 space-y-1.5 hover:border-zinc-700 transition-colors"
            >
              {card.badge && (
                <span className="inline-block rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-mono font-semibold uppercase tracking-wider text-emerald-300">
                  {card.badge}
                </span>
              )}
              <div className="text-[14px] font-semibold text-zinc-100">{card.title}</div>
              <p className="text-[13px] leading-relaxed text-zinc-400">{card.text}</p>
            </div>
          ))}
        </div>
      )

    case 'flow':
      return (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3">
          {block.steps.map((s, idx) => (
            <div
              key={idx}
              className="rounded-lg border border-zinc-800 bg-zinc-950/80 p-3.5 space-y-1.5 relative"
            >
              <div className="flex items-center justify-between">
                <span className="rounded bg-emerald-500/15 border border-emerald-500/30 px-2 py-0.5 font-mono text-[11px] font-bold text-emerald-300">
                  {s.step}
                </span>
                {idx < block.steps.length - 1 && (
                  <ChevronRight className="h-3.5 w-3.5 text-zinc-600 hidden xl:block" />
                )}
              </div>
              <div className="text-[13.5px] font-semibold text-zinc-100 pt-0.5">{s.title}</div>
              <p className="text-[12.5px] leading-relaxed text-zinc-400">{s.detail}</p>
            </div>
          ))}
        </div>
      )
  }
}

interface SearchHit {
  pageId: string
  pageTitle: string
  category: string
  sectionId: string
  sectionTitle: string
  snippet: string
}

function searchDocPages(query: string): SearchHit[] {
  const q = query.trim().toLowerCase()
  if (!q) return []
  const hits: SearchHit[] = []

  for (const page of DOC_PAGES) {
    for (const sec of page.sections) {
      let matchedText = ''
      if (
        page.title.toLowerCase().includes(q) ||
        page.description.toLowerCase().includes(q) ||
        sec.title.toLowerCase().includes(q)
      ) {
        matchedText = page.description
      } else {
        for (const b of sec.blocks) {
          const blob = JSON.stringify(b).toLowerCase()
          if (blob.includes(q)) {
            if (b.type === 'paragraph') matchedText = b.text
            else if (b.type === 'callout') matchedText = `${b.title}: ${b.text}`
            else if (b.type === 'endpoints') {
              const ep = b.items.find(
                (it) =>
                  it.path.toLowerCase().includes(q) ||
                  it.summary.toLowerCase().includes(q) ||
                  (it.params || '').toLowerCase().includes(q),
              )
              matchedText = ep ? `${ep.method} ${ep.path} — ${ep.summary}` : sec.title
            } else {
              matchedText = sec.title
            }
            break
          }
        }
      }

      if (matchedText) {
        hits.push({
          pageId: page.id,
          pageTitle: page.title,
          category: page.category,
          sectionId: sec.id,
          sectionTitle: sec.title,
          snippet: matchedText.slice(0, 110),
        })
      }
      if (hits.length >= 12) return hits
    }
  }
  return hits
}

export function DocsPortal() {
  const [activeId, setActiveId] = React.useState<string>('overview')
  const [activeSectionId, setActiveSectionId] = React.useState<string>('')
  const [searchQuery, setSearchQuery] = React.useState('')
  const [searchOpen, setSearchOpen] = React.useState(false)
  const [mobileMenuOpen, setMobileMenuOpen] = React.useState(false)
  const searchInputRef = React.useRef<HTMLInputElement>(null)
  const searchWrapRef = React.useRef<HTMLDivElement>(null)

  // Hydrate initial page from ?page=... query param
  React.useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    const p = params.get('page')
    if (p && (p === 'playbook' || DOC_PAGES.some((d) => d.id === p))) {
      setActiveId(p)
    }
  }, [])

  // Keyboard shortcut Ctrl+K or '/' to focus docs search
  React.useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        searchInputRef.current?.focus()
        setSearchOpen(true)
      } else if (e.key === 'Escape') {
        setSearchOpen(false)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  // Close search dropdown on outside click
  React.useEffect(() => {
    function onClick(e: MouseEvent) {
      if (searchWrapRef.current && !searchWrapRef.current.contains(e.target as Node)) {
        setSearchOpen(false)
      }
    }
    document.addEventListener('mousedown', onClick)
    return () => document.removeEventListener('mousedown', onClick)
  }, [])

  const isPlaybook = activeId === 'playbook'
  const activeIndex = DOC_PAGES.findIndex((p) => p.id === activeId)
  const currentPage: DocPage = DOC_PAGES[activeIndex >= 0 ? activeIndex : 0]
  const prevPage = !isPlaybook && activeIndex > 0 ? DOC_PAGES[activeIndex - 1] : null
  const nextPage = !isPlaybook && activeIndex >= 0 && activeIndex < DOC_PAGES.length - 1 ? DOC_PAGES[activeIndex + 1] : null

  // Highlight active section in right TOC while scrolling
  React.useEffect(() => {
    if (isPlaybook) return
    const ids = currentPage.sections.map((s) => s.id)
    setActiveSectionId(ids[0] || '')
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries.find((e) => e.isIntersecting)
        if (visible?.target?.id) setActiveSectionId(visible.target.id)
      },
      { rootMargin: '-80px 0px -65% 0px', threshold: 0.1 },
    )
    for (const id of ids) {
      const el = document.getElementById(id)
      if (el) observer.observe(el)
    }
    return () => observer.disconnect()
  }, [currentPage, isPlaybook])

  const searchHits = React.useMemo(() => searchDocPages(searchQuery), [searchQuery])

  function selectPage(pageId: string, sectionId?: string) {
    setActiveId(pageId)
    setMobileMenuOpen(false)
    setSearchOpen(false)
    setSearchQuery('')
    const nextUrl = `/docs?page=${encodeURIComponent(pageId)}${sectionId ? `#${sectionId}` : ''}`
    window.history.replaceState(null, '', nextUrl)

    if (sectionId) {
      setTimeout(() => {
        document.getElementById(sectionId)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
      }, 60)
    } else {
      window.scrollTo({ top: 0, behavior: 'smooth' })
    }
  }

  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100 flex flex-col">
      {/* Top Documentation Bar */}
      <header className="sticky top-0 z-40 h-14 border-b border-zinc-800/90 bg-zinc-950/95 backdrop-blur">
        <div className="mx-auto h-full max-w-[1600px] px-4 sm:px-6 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
              className="lg:hidden rounded border border-zinc-800 p-1.5 text-zinc-400 hover:text-zinc-100"
              aria-label="Toggle documentation menu"
            >
              {mobileMenuOpen ? <X className="h-4 w-4" /> : <Menu className="h-4 w-4" />}
            </button>

            <Link href="/" className="flex items-center gap-2.5 shrink-0">
              <img src="/logo.svg" alt="NeuroTrade" className="h-7 w-7 rounded-lg" />
              <span className="text-sm font-bold tracking-tight text-zinc-50">
                NEURO <span className="text-emerald-400">TRADE</span>
              </span>
            </Link>
            <span className="text-zinc-700">/</span>
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-emerald-300 bg-emerald-500/10 border border-emerald-500/30 rounded px-2 py-0.5">
              <BookOpen className="h-3 w-3" /> Docs
            </span>
            <span className="hidden sm:inline-block text-[11px] font-mono text-zinc-500">v2.3</span>
          </div>

          {/* Search Bar */}
          <div ref={searchWrapRef} className="relative flex-1 max-w-md hidden sm:block">
            <div className="relative">
              <Search className="h-3.5 w-3.5 text-zinc-500 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                ref={searchInputRef}
                value={searchQuery}
                onChange={(e) => {
                  setSearchQuery(e.target.value)
                  setSearchOpen(true)
                }}
                onFocus={() => setSearchOpen(true)}
                placeholder="Search docs, APIs, trailing stops, Ollama…"
                className="w-full rounded-lg border border-zinc-800 bg-zinc-900/90 pl-9 pr-14 py-1.5 text-xs text-zinc-100 placeholder:text-zinc-500 focus:border-emerald-500/60 focus:outline-none"
              />
              <kbd className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded border border-zinc-700 bg-zinc-950 px-1.5 py-0.5 font-mono text-[10px] text-zinc-500">
                Ctrl K
              </kbd>
            </div>

            {searchOpen && searchQuery.trim().length > 0 && (
              <div className="absolute left-0 right-0 mt-1.5 max-h-80 overflow-y-auto rounded-lg border border-zinc-700 bg-zinc-900 shadow-2xl z-50">
                {searchHits.length === 0 ? (
                  <div className="px-4 py-5 text-center text-xs text-zinc-500">
                    No matching documentation sections for &ldquo;{searchQuery}&rdquo;
                  </div>
                ) : (
                  searchHits.map((hit, idx) => (
                    <button
                      key={`${hit.pageId}-${hit.sectionId}-${idx}`}
                      type="button"
                      onClick={() => selectPage(hit.pageId, hit.sectionId)}
                      className="w-full text-left px-3.5 py-2.5 border-b border-zinc-800 last:border-0 hover:bg-zinc-800/80 transition-colors"
                    >
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <span className="font-semibold text-zinc-100">{hit.pageTitle}</span>
                        <span className="text-[10px] text-emerald-400 font-mono">{hit.category}</span>
                      </div>
                      <div className="text-[11px] text-emerald-300/90 mt-0.5">{hit.sectionTitle}</div>
                      <div className="text-[11px] text-zinc-400 truncate mt-0.5">{hit.snippet}</div>
                    </button>
                  ))
                )}
              </div>
            )}
          </div>

          {/* Right Actions */}
          <div className="flex items-center gap-2 shrink-0">
            <a
              href="http://localhost:8000/docs"
              target="_blank"
              rel="noopener noreferrer"
              className="hidden md:inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 hover:border-zinc-700 px-2.5 py-1.5 text-xs text-zinc-300 hover:text-zinc-100 transition-colors"
            >
              OpenAPI <ExternalLink className="h-3 w-3 opacity-70" />
            </a>
            <Link
              href="/"
              className="inline-flex items-center gap-1.5 rounded-md bg-emerald-600 hover:bg-emerald-500 px-3 py-1.5 text-xs font-semibold text-white transition-colors"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Back to Terminal
            </Link>
          </div>
        </div>
      </header>

      {/* Main 3-Column Documentation Body */}
      <div className="flex-1 mx-auto w-full max-w-[1600px] px-4 sm:px-6 flex gap-8">
        {/* Left Navigation Sidebar */}
        <aside
          className={cn(
            'lg:block lg:w-64 xl:w-72 shrink-0 border-r border-zinc-800/80 py-6 pr-4',
            mobileMenuOpen
              ? 'fixed inset-y-14 left-0 z-30 w-72 bg-zinc-950 px-4 overflow-y-auto shadow-2xl'
              : 'hidden lg:sticky lg:top-14 lg:h-[calc(100vh-3.5rem)] lg:overflow-y-auto',
          )}
        >
          <nav className="space-y-6">
            {DOC_CATEGORIES.map((category) => {
              const pages = DOC_PAGES.filter((p) => p.category === category)
              return (
                <div key={category} className="space-y-1.5">
                  <div className="flex items-center gap-2 px-2 text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                    <span className="text-emerald-400/90">{CATEGORY_ICONS[category]}</span>
                    {category}
                  </div>
                  <div className="space-y-0.5">
                    {pages.map((p) => {
                      const active = activeId === p.id
                      return (
                        <button
                          key={p.id}
                          type="button"
                          onClick={() => selectPage(p.id)}
                          className={cn(
                            'w-full flex items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-[13px] transition-colors',
                            active
                              ? 'bg-emerald-500/15 text-emerald-300 font-semibold border border-emerald-500/30'
                              : 'text-zinc-400 hover:text-zinc-100 hover:bg-zinc-900',
                          )}
                        >
                          <span className="truncate">{p.title}</span>
                          {p.badge && (
                            <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-[9px] font-mono uppercase text-emerald-300 shrink-0">
                              {p.badge}
                            </span>
                          )}
                        </button>
                      )
                    })}
                  </div>
                </div>
              )
            })}

            {/* Editable User Playbook Link */}
            <div className="pt-4 border-t border-zinc-800/90 space-y-1.5">
              <div className="flex items-center gap-2 px-2 text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                <FileEdit className="h-3.5 w-3.5 text-emerald-400/90" />
                User Workspace
              </div>
              <button
                type="button"
                onClick={() => selectPage('playbook')}
                className={cn(
                  'w-full flex items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-[13px] transition-colors',
                  isPlaybook
                    ? 'bg-emerald-500/15 text-emerald-300 font-semibold border border-emerald-500/30'
                    : 'text-zinc-400 hover:text-zinc-100 hover:bg-zinc-900',
                )}
              >
                <span className="truncate">Editable Trading Playbook</span>
                <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-[9px] font-mono uppercase text-zinc-300">
                  .md
                </span>
              </button>
            </div>
          </nav>
        </aside>

        {/* Center Article Canvas */}
        <main className="flex-1 min-w-0 py-8 pb-16">
          {isPlaybook ? (
            <div className="space-y-4">
              <div className="space-y-1">
                <div className="text-xs font-mono text-emerald-400">Docs / User Workspace</div>
                <h1 className="text-2xl font-bold tracking-tight text-zinc-50">
                  Editable Trading Playbook
                </h1>
                <p className="text-sm text-zinc-400">
                  Write and persist your own custom rules, checklists, and session notes directly to{' '}
                  <code className="text-emerald-300 font-mono text-xs">docs/NEUROTRADE_GUIDE.md</code>.
                </p>
              </div>
              <DocsView />
            </div>
          ) : (
            <article className="max-w-3xl space-y-10">
              {/* Page Header */}
              <header className="space-y-3 border-b border-zinc-800/90 pb-6">
                <div className="flex items-center gap-2 text-xs font-mono text-emerald-400">
                  <span>Docs</span>
                  <ChevronRight className="h-3 w-3 text-zinc-600" />
                  <span>{currentPage.category}</span>
                  <span className="text-zinc-700">·</span>
                  <span className="text-zinc-500">{currentPage.readTime}</span>
                </div>
                <div className="flex flex-wrap items-center gap-3">
                  <h1 className="text-3xl font-bold tracking-tight text-zinc-50">{currentPage.title}</h1>
                  {currentPage.badge && (
                    <span className="rounded-full border border-emerald-500/35 bg-emerald-500/10 px-2.5 py-0.5 text-[11px] font-mono font-semibold text-emerald-300">
                      {currentPage.badge}
                    </span>
                  )}
                </div>
                <p className="text-[15px] leading-relaxed text-zinc-400">{currentPage.description}</p>
              </header>

              {/* Sections */}
              <div className="space-y-10">
                {currentPage.sections.map((section) => (
                  <section key={section.id} id={section.id} className="scroll-mt-20 space-y-4">
                    <h2 className="text-xl font-bold tracking-tight text-zinc-100 border-b border-zinc-800/70 pb-2">
                      {section.title}
                    </h2>
                    <div className="space-y-4">
                      {section.blocks.map((block, bIdx) => (
                        <RenderBlock key={bIdx} block={block} />
                      ))}
                    </div>
                  </section>
                ))}
              </div>

              {/* Prev / Next Navigation */}
              <footer className="pt-8 mt-8 border-t border-zinc-800/90 grid grid-cols-1 sm:grid-cols-2 gap-3">
                {prevPage ? (
                  <button
                    type="button"
                    onClick={() => selectPage(prevPage.id)}
                    className="rounded-lg border border-zinc-800 bg-zinc-900/50 hover:border-emerald-500/40 p-4 text-left transition-colors group"
                  >
                    <div className="text-[11px] text-zinc-500 flex items-center gap-1">
                      <ArrowLeft className="h-3 w-3 group-hover:-translate-x-0.5 transition-transform" />
                      Previous
                    </div>
                    <div className="text-sm font-semibold text-zinc-100 group-hover:text-emerald-300 mt-1">
                      {prevPage.title}
                    </div>
                  </button>
                ) : (
                  <div />
                )}

                {nextPage && (
                  <button
                    type="button"
                    onClick={() => selectPage(nextPage.id)}
                    className="rounded-lg border border-zinc-800 bg-zinc-900/50 hover:border-emerald-500/40 p-4 text-right transition-colors group"
                  >
                    <div className="text-[11px] text-zinc-500 inline-flex items-center gap-1">
                      Next
                      <ArrowRight className="h-3 w-3 group-hover:translate-x-0.5 transition-transform" />
                    </div>
                    <div className="text-sm font-semibold text-zinc-100 group-hover:text-emerald-300 mt-1">
                      {nextPage.title}
                    </div>
                  </button>
                )}
              </footer>
            </article>
          )}
        </main>

        {/* Right Sticky "On This Page" TOC */}
        {!isPlaybook && (
          <aside className="hidden xl:block w-56 shrink-0 py-8 sticky top-14 h-[calc(100vh-3.5rem)] overflow-y-auto">
            <div className="space-y-2.5 border-l border-zinc-800/90 pl-4">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
                On This Page
              </div>
              <div className="space-y-1.5">
                {currentPage.sections.map((sec) => {
                  const active = activeSectionId === sec.id
                  return (
                    <button
                      key={sec.id}
                      type="button"
                      onClick={() =>
                        document.getElementById(sec.id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
                      }
                      className={cn(
                        'block w-full text-left text-xs leading-snug transition-colors',
                        active ? 'text-emerald-400 font-semibold' : 'text-zinc-500 hover:text-zinc-200',
                      )}
                    >
                      {sec.title}
                    </button>
                  )
                })}
              </div>
            </div>
          </aside>
        )}
      </div>
    </div>
  )
}
