import type { Metadata } from 'next'
import { DocsPortal } from '@/components/docs/docs-portal'

export const metadata: Metadata = {
  title: 'Documentation — NeuroTrade Platform Guide & API Reference',
  description:
    'Complete user documentation for NeuroTrade: ACID execution, breakeven & trailing stop protection, 5-agent Ollama/Gemini ReAct tool calling, ML Lab, dynamic Portfolio Optimizer, Strategy Studio, and REST API reference.',
}

export default function DocsPage() {
  return <DocsPortal />
}
