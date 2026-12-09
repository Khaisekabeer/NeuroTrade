'use client'

import * as React from 'react'
import ReactMarkdown from 'react-markdown'
import {
  BookOpen,
  Edit3,
  Eye,
  Columns2,
  Save,
  RotateCcw,
  Download,
  Loader2,
  FileText,
} from 'lucide-react'
import { Panel } from '../layout/panel'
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

type ViewMode = 'read' | 'split' | 'edit'

function slugify(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9\s-]/g, '')
    .trim()
    .replace(/\s+/g, '-')
}

function extractHeadings(md: string): { id: string; title: string }[] {
  const out: { id: string; title: string }[] = []
  for (const line of md.split(/\r?\n/)) {
    const m = /^##\s+(.+)$/.exec(line.trim())
    if (m) {
      const title = m[1].trim()
      out.push({ id: slugify(title), title })
    }
  }
  return out
}

function MarkdownPreview({ content }: { content: string }) {
  return (
    <div className="space-y-4 text-[13px] leading-relaxed text-zinc-200">
      <ReactMarkdown
        components={{
          h1: ({ children }) => (
            <h1 className="text-xl font-bold tracking-tight text-zinc-50 border-b border-zinc-800 pb-2.5">
              {children}
            </h1>
          ),
          h2: ({ children }) => {
            const text = String(children ?? '')
            return (
              <h2
                id={slugify(text)}
                className="scroll-mt-16 text-[15px] font-bold tracking-tight text-emerald-400 pt-3 border-t border-zinc-800/80 first:border-t-0 first:pt-0"
              >
                {children}
              </h2>
            )
          },
          h3: ({ children }) => (
            <h3 className="text-[13px] font-semibold text-zinc-100 pt-1">{children}</h3>
          ),
          p: ({ children }) => <p className="text-zinc-300 leading-relaxed">{children}</p>,
          ul: ({ children }) => <ul className="list-disc pl-5 space-y-1.5 text-zinc-300">{children}</ul>,
          ol: ({ children }) => <ol className="list-decimal pl-5 space-y-1.5 text-zinc-300">{children}</ol>,
          li: ({ children }) => <li className="leading-relaxed">{children}</li>,
          strong: ({ children }) => <strong className="font-semibold text-zinc-100">{children}</strong>,
          hr: () => <hr className="border-zinc-800 my-4" />,
          blockquote: ({ children }) => (
            <blockquote className="border-l-2 border-emerald-500/60 bg-emerald-500/5 px-3.5 py-2 rounded-r text-zinc-200">
              {children}
            </blockquote>
          ),
          code: ({ className, children }) => {
            const isBlock = Boolean(className)
            if (isBlock) {
              return (
                <code className="block rounded-md border border-zinc-800 bg-zinc-950 p-3 font-mono text-xs text-zinc-200 overflow-x-auto">
                  {children}
                </code>
              )
            }
            return (
              <code className="rounded bg-zinc-800/90 border border-zinc-700/60 px-1.5 py-0.5 font-mono text-[11px] text-emerald-300">
                {children}
              </code>
            )
          },
          table: ({ children }) => (
            <div className="overflow-x-auto rounded-md border border-zinc-800">
              <table className="w-full text-xs border-collapse">{children}</table>
            </div>
          ),
          thead: ({ children }) => (
            <thead className="bg-zinc-950 text-zinc-300 border-b border-zinc-800">{children}</thead>
          ),
          th: ({ children }) => <th className="text-left font-semibold px-3 py-2">{children}</th>,
          td: ({ children }) => <td className="px-3 py-2 border-t border-zinc-800/70 text-zinc-300 align-top">{children}</td>,
          a: ({ href, children }) => (
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-emerald-400 hover:underline"
            >
              {children}
            </a>
          ),
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  )
}

export function DocsView() {
  const [content, setContent] = React.useState('')
  const [savedContent, setSavedContent] = React.useState('')
  const [docPath, setDocPath] = React.useState('docs/NEUROTRADE_GUIDE.md')
  const [updatedAt, setUpdatedAt] = React.useState<number | null>(null)
  const [loading, setLoading] = React.useState(true)
  const [saving, setSaving] = React.useState(false)
  const [mode, setMode] = React.useState<ViewMode>('read')

  const dirty = content !== savedContent
  const headings = React.useMemo(() => extractHeadings(content), [content])

  const loadDocs = React.useCallback(async () => {
    setLoading(true)
    try {
      const res = await fetch('/api/docs', { cache: 'no-store' })
      const data = await res.json()
      if (data?.content) {
        setContent(data.content)
        setSavedContent(data.content)
        if (data.path) setDocPath(data.path)
        if (data.updatedAt) setUpdatedAt(data.updatedAt)
      }
    } catch {
      toast.error('Could not load documentation from backend')
    } finally {
      setLoading(false)
    }
  }, [])

  React.useEffect(() => {
    loadDocs()
  }, [loadDocs])

  const handleSave = React.useCallback(async () => {
    if (!content.trim()) {
      toast.error('Documentation cannot be empty')
      return
    }
    setSaving(true)
    try {
      const res = await fetch('/api/docs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content }),
      })
      const data = await res.json()
      if (res.ok && data?.ok) {
        setSavedContent(content)
        if (data.updatedAt) setUpdatedAt(data.updatedAt)
        toast.success('Documentation saved', { description: `Written to ${docPath}` })
      } else {
        toast.error('Save failed', { description: data?.error || data?.detail || 'Backend error' })
      }
    } catch (e: any) {
      toast.error('Save error', { description: e?.message })
    } finally {
      setSaving(false)
    }
  }, [content, docPath])

  // Ctrl+S / Cmd+S shortcut while editing
  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's' && mode !== 'read') {
        e.preventDefault()
        handleSave()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [handleSave, mode])

  async function handleReset() {
    setSaving(true)
    try {
      const res = await fetch('/api/docs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'reset' }),
      })
      const data = await res.json()
      if (res.ok && data?.ok) {
        setContent(data.content)
        setSavedContent(data.content)
        if (data.updatedAt) setUpdatedAt(data.updatedAt)
        toast.success('Restored default plain-English guide')
      } else {
        toast.error('Reset failed')
      }
    } finally {
      setSaving(false)
    }
  }

  function handleDownload() {
    const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = 'NEUROTRADE_GUIDE.md'
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      {/* Left: Clickable Table of Contents */}
      <div className="lg:col-span-3">
        <Panel
          title="Contents"
          subtitle={`${headings.length} sections`}
          icon={<BookOpen className="h-4 w-4" />}
          bodyClassName="p-2.5 space-y-1 max-h-[75vh] overflow-y-auto"
        >
          {headings.length === 0 ? (
            <div className="text-xs text-zinc-500 p-2">Add ## headings to build contents.</div>
          ) : (
            headings.map((h) => (
              <button
                key={h.id}
                type="button"
                onClick={() => {
                  if (mode === 'edit') setMode('split')
                  setTimeout(() => {
                    document.getElementById(h.id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
                  }, 40)
                }}
                className="w-full text-left rounded px-2.5 py-1.5 text-xs text-zinc-300 hover:text-zinc-50 hover:bg-zinc-800/70 transition-colors truncate"
                title={h.title}
              >
                {h.title}
              </button>
            ))
          )}
          <div className="pt-3 mt-3 border-t border-zinc-800 px-2 space-y-1 text-[11px] text-zinc-400">
            <div className="flex items-center gap-1.5 font-mono text-zinc-300">
              <FileText className="h-3.5 w-3.5 text-emerald-400 shrink-0" />
              <span className="truncate">{docPath}</span>
            </div>
            {updatedAt && (
              <div className="text-[11px] text-zinc-500">
                Updated {new Date(updatedAt).toLocaleString()}
              </div>
            )}
          </div>
        </Panel>
      </div>

      {/* Right: Reader & Live Markdown Editor */}
      <div className="lg:col-span-9">
        <Panel
          title="NeuroTrade Plain-English Guide & Playbook"
          subtitle={dirty ? 'Unsaved changes (Ctrl+S to save)' : 'Saved to disk'}
          icon={<FileText className="h-4 w-4" />}
          actions={
            <div className="flex flex-wrap items-center gap-1.5">
              {/* Mode Switcher */}
              <div className="inline-flex rounded border border-zinc-800 bg-zinc-950 p-0.5">
                {(
                  [
                    { id: 'read', label: 'Read', icon: <Eye className="h-3 w-3" /> },
                    { id: 'split', label: 'Split', icon: <Columns2 className="h-3 w-3" /> },
                    { id: 'edit', label: 'Edit', icon: <Edit3 className="h-3 w-3" /> },
                  ] as const
                ).map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => setMode(m.id)}
                    className={cn(
                      'inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] font-medium transition-colors',
                      mode === m.id
                        ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
                        : 'text-zinc-400 hover:text-zinc-200',
                    )}
                  >
                    {m.icon} {m.label}
                  </button>
                ))}
              </div>

              <button
                type="button"
                onClick={handleSave}
                disabled={saving || !dirty}
                className={cn(
                  'inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-xs font-semibold transition-colors',
                  dirty
                    ? 'bg-emerald-600 hover:bg-emerald-500 text-white'
                    : 'border border-zinc-800 bg-zinc-900 text-zinc-500 cursor-not-allowed',
                )}
              >
                {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                Save
              </button>

              <button
                type="button"
                onClick={handleDownload}
                title="Download Markdown file"
                className="inline-flex items-center gap-1 rounded border border-zinc-800 bg-zinc-950 hover:bg-zinc-800 px-2 py-1 text-[11px] text-zinc-300 transition-colors"
              >
                <Download className="h-3 w-3" /> .md
              </button>

              <AlertDialog>
                <AlertDialogTrigger asChild>
                  <button
                    type="button"
                    disabled={saving}
                    title="Restore default guide"
                    className="inline-flex items-center gap-1 rounded border border-zinc-800 bg-zinc-950 hover:border-rose-500/40 hover:text-rose-300 px-2 py-1 text-[11px] text-zinc-400 transition-colors"
                  >
                    <RotateCcw className="h-3 w-3" /> Reset
                  </button>
                </AlertDialogTrigger>
                <AlertDialogContent className="bg-zinc-900 border-zinc-800">
                  <AlertDialogHeader>
                    <AlertDialogTitle className="text-zinc-100">Reset documentation to default?</AlertDialogTitle>
                    <AlertDialogDescription className="text-zinc-400">
                      This will overwrite your custom notes in {docPath} with the built-in NeuroTrade plain-English guide.
                    </AlertDialogDescription>
                  </AlertDialogHeader>
                  <AlertDialogFooter>
                    <AlertDialogCancel className="bg-zinc-800 border-zinc-700 text-zinc-200">Cancel</AlertDialogCancel>
                    <AlertDialogAction onClick={handleReset} className="bg-rose-600 hover:bg-rose-700 text-white">
                      Reset Guide
                    </AlertDialogAction>
                  </AlertDialogFooter>
                </AlertDialogContent>
              </AlertDialog>
            </div>
          }
          bodyClassName="p-0"
        >
          {loading ? (
            <div className="flex items-center justify-center py-16 text-xs text-zinc-400 gap-2">
              <Loader2 className="h-4 w-4 animate-spin" /> Loading documentation…
            </div>
          ) : (
            <div
              className={cn(
                'grid',
                mode === 'split' ? 'grid-cols-1 xl:grid-cols-2 divide-y xl:divide-y-0 xl:divide-x divide-zinc-800' : 'grid-cols-1',
              )}
            >
              {(mode === 'edit' || mode === 'split') && (
                <div className="flex flex-col">
                  <div className="px-3.5 py-2 border-b border-zinc-800 bg-zinc-950/70 flex items-center justify-between text-[11px] text-zinc-400">
                    <span className="font-semibold text-zinc-300">Markdown Editor</span>
                    <span className="font-mono">{content.length.toLocaleString()} chars</span>
                  </div>
                  <textarea
                    value={content}
                    onChange={(e) => setContent(e.target.value)}
                    spellCheck={false}
                    className="w-full min-h-[68vh] bg-zinc-950/90 p-4 font-mono text-xs leading-relaxed text-zinc-100 focus:outline-none resize-y"
                    placeholder="# Write your NeuroTrade documentation or trading playbook here..."
                  />
                </div>
              )}

              {(mode === 'read' || mode === 'split') && (
                <div className="p-5 sm:p-6 max-h-[75vh] overflow-y-auto bg-zinc-900/40">
                  <MarkdownPreview content={content} />
                </div>
              )}
            </div>
          )}
        </Panel>
      </div>
    </div>
  )
}
