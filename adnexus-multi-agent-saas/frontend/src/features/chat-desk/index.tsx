import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Code2,
  FileSearch,
  Hand,
  Loader2,
  Plus,
  RotateCcw,
  Search,
  Send,
  ShieldAlert,
  Sparkles,
  Square,
  Wifi,
  WifiOff,
  Wrench,
  X,
  XCircle,
} from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useAuthStore } from '@/stores/auth-store'
import { parseMarkSegments } from '@/features/knowledge-rag/types'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from '@/components/ui/collapsible'
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { AdNexusHeader } from '@/components/layout/adnexus-header'
import { Main } from '@/components/layout/main'

interface ActiveRunInfo {
  run_id: string
  kind: 'customer_turn' | 'regenerate' | 'hitl_resume'
  status: string
  started_at: string
}

interface ChatSessionItem {
  id: string
  title: string
  mode: 'agent_auto' | 'pending_approval' | 'human_takeover'
  intent_level: string
  extracted_profile: Record<string, unknown>
  rag_citations: {
    doc_title: string
    category: string
    content: string
    rrf_score?: number
    rerank_score?: number | null
  }[]
  pending_interrupt: {
    reason?: string
    requested_rate?: number
    bd_limit_quote?: number
    standard_quote?: number
    channel_floor_quote?: number
    product_category?: string
    billing_mode?: string
  } | null
  has_active_run?: boolean
  active_run?: ActiveRunInfo | null
  updated_at: string
}

interface ChatMessageItem {
  id: string
  sender_type: 'customer' | 'agent' | 'human_bd' | 'system'
  sender_name: string
  content: string
  tool_calls?: { tool: string; latency_ms: number }[] | null
  status?: 'completed' | 'stopped' | 'error'
  created_at: string
}

interface ChatSearchHitItem {
  message_id: string
  session_id: string
  tenant_id: string
  session_title: string
  sender_type: string
  sender_name: string
  status: string
  score: number
  highlight: string
  created_at: string
}

interface ChatSearchResponse {
  query: string
  engine: 'elasticsearch' | 'postgres_fallback'
  took_ms: number
  total: number
  hits: ChatSearchHitItem[]
}

interface StreamToolItem {
  tool: string
  latency_ms?: number
  running: boolean
}

type SseEvent =
  | { type: 'ack'; session_id: string; run_id?: string; stream_id?: string; kind?: string }
  | { type: 'stage'; stage: string; label: string; run_id?: string; stream_id?: string }
  | { type: 'tool_start'; tool: string; label: string; run_id?: string; stream_id?: string }
  | { type: 'tool_end'; tool: string; latency_ms: number; run_id?: string; stream_id?: string }
  | { type: 'token'; delta: string; run_id?: string; stream_id?: string }
  | { type: 'clear_draft_tokens'; run_id?: string; stream_id?: string }
  | {
      type: 'profile'
      extracted_profile: Record<string, unknown>
      intent_level: string
      run_id?: string
      stream_id?: string
    }
  | {
      type: 'citations'
      citations: ChatSessionItem['rag_citations']
      run_id?: string
      stream_id?: string
    }
  | {
      type: 'done'
      mode: string
      pending_interrupt: unknown
      assistant_reply: string | null
      run_id?: string
      stream_id?: string
    }
  | {
      type: 'stopped'
      mode: string
      partial_reply: string
      run_id?: string
      stream_id?: string
    }
  | { type: 'error'; message: string; run_id?: string; stream_id?: string }

class SessionConflictError extends Error {
  activeRunId: string

  constructor(activeRunId: string, message = '当前会话正在生成回复中') {
    super(message)
    this.name = 'SessionConflictError'
    this.activeRunId = activeRunId
  }
}

const MODE_META: Record<string, { label: string; dot: string }> = {
  agent_auto: { label: 'AI 托管', dot: 'bg-[var(--brand-sage)]' },
  pending_approval: { label: '待特批 HITL', dot: 'bg-destructive animate-pulse' },
  human_takeover: { label: '真人接管', dot: 'bg-amber-500' },
}

const INTENT_STYLE: Record<string, string> = {
  S: 'bg-[var(--brand-clay-soft)] text-[var(--brand-clay)] border-[var(--brand-clay)]/30',
  A: 'bg-[var(--brand-sage-soft)] text-[var(--brand-sage)] border-[var(--brand-sage)]/30',
  B: 'bg-secondary text-secondary-foreground border-border',
  C: 'bg-muted text-muted-foreground border-border',
}

function escapeRegExpLiteral(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function buildChatHighlightRegex(query: string): RegExp | null {
  const cleaned = query.trim()
  if (!cleaned) return null

  const rawTokens = cleaned.split(/\s+/).filter(Boolean)
  const uniqueTokens = Array.from(new Set([cleaned, ...rawTokens])).sort(
    (a, b) => b.length - a.length
  )
  const patterns = uniqueTokens
    .map((token) => {
      const escaped = escapeRegExpLiteral(token)
      return token.length > 1 ? escaped.replace(/%/g, '\\s*%') : escaped
    })
    .filter(Boolean)

  if (patterns.length === 0) return null
  return new RegExp(`(${patterns.join('|')})`, 'gi')
}

function renderTextWithQueryHighlight(
  text: string,
  highlightRegex?: RegExp | null
): React.ReactNode {
  if (!highlightRegex || !text) return text
  const parts = text.split(highlightRegex)
  if (parts.length <= 1) return text

  return parts.map((part, idx) =>
    idx % 2 === 1 && part ? (
      <mark
        key={idx}
        className='rounded bg-amber-200/85 px-0.5 font-medium text-foreground dark:bg-amber-500/35'
      >
        {part}
      </mark>
    ) : (
      <Fragment key={idx}>{part}</Fragment>
    )
  )
}

function renderInlineMarkdown(text: string, highlightRegex?: RegExp | null): React.ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g)
  return parts.map((part, idx) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return (
        <strong key={idx} className='font-semibold text-foreground'>
          {renderTextWithQueryHighlight(part.slice(2, -2), highlightRegex)}
        </strong>
      )
    }
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
      return (
        <code
          key={idx}
          className='rounded bg-secondary px-1 py-0.5 font-num text-[12px] text-foreground'
        >
          {renderTextWithQueryHighlight(part.slice(1, -1), highlightRegex)}
        </code>
      )
    }
    return <Fragment key={idx}>{renderTextWithQueryHighlight(part, highlightRegex)}</Fragment>
  })
}

function FormattedChatContent({
  content,
  highlightRegex,
}: {
  content: string
  highlightRegex?: RegExp | null
}) {
  const lines = content.split('\n')
  return (
    <div className='space-y-1.5 text-[13.5px] leading-relaxed text-foreground/95'>
      {lines.map((line, idx) => {
        const trimmed = line.trim()
        if (!trimmed) return <div key={idx} className='h-1' />
        if (trimmed.startsWith('### ')) {
          return (
            <h4 key={idx} className='pt-1 text-xs font-semibold tracking-wide text-foreground'>
              {renderInlineMarkdown(trimmed.slice(4), highlightRegex)}
            </h4>
          )
        }
        if (trimmed.startsWith('## ')) {
          return (
            <h3 key={idx} className='pt-1.5 text-sm font-semibold text-foreground'>
              {renderInlineMarkdown(trimmed.slice(3), highlightRegex)}
            </h3>
          )
        }
        if (trimmed.startsWith('> ')) {
          return (
            <blockquote
              key={idx}
              className='border-s-2 border-[var(--brand-clay)]/50 ps-2.5 text-xs text-muted-foreground'
            >
              {renderInlineMarkdown(trimmed.slice(2), highlightRegex)}
            </blockquote>
          )
        }
        if (trimmed.startsWith('- ') || trimmed.startsWith('* ')) {
          return (
            <div key={idx} className='flex gap-2 ps-0.5'>
              <span className='select-none text-[var(--brand-clay)]'>•</span>
              <span className='min-w-0 flex-1'>
                {renderInlineMarkdown(trimmed.slice(2), highlightRegex)}
              </span>
            </div>
          )
        }
        return <p key={idx}>{renderInlineMarkdown(line, highlightRegex)}</p>
      })}
    </div>
  )
}

function CollapsibleToolStepper({
  tools,
}: {
  tools: { tool: string; latency_ms: number }[]
}) {
  const totalMs = tools.reduce((acc, t) => acc + (t.latency_ms || 0), 0)
  return (
    <Collapsible>
      <CollapsibleTrigger asChild>
        <button
          type='button'
          className='inline-flex items-center gap-1.5 rounded-lg border border-border/80 bg-secondary/50 px-2.5 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground'
        >
          <Wrench className='h-3 w-3 text-[var(--brand-clay)]' />
          <span>已执行 {tools.length} 项工具调用</span>
          <span className='font-num'>· {totalMs}ms</span>
          <ChevronDown className='h-3 w-3' />
        </button>
      </CollapsibleTrigger>
      <CollapsibleContent className='CollapsibleContent'>
        <div className='mt-2 space-y-1 rounded-lg border border-border/70 bg-background/80 p-2 text-[11px]'>
          {tools.map((tc, i) => (
            <div key={i} className='flex items-center justify-between gap-2 px-1 py-0.5'>
              <span className='flex items-center gap-1.5 font-mono text-foreground/85'>
                <span className='h-1.5 w-1.5 rounded-full bg-[var(--brand-sage)]' />
                {tc.tool}
              </span>
              <span className='font-num text-muted-foreground'>{tc.latency_ms}ms</span>
            </div>
          ))}
        </div>
      </CollapsibleContent>
    </Collapsible>
  )
}

function PriceGuardrailMeter({
  profile,
  pendingInterrupt,
}: {
  profile: Record<string, unknown>
  pendingInterrupt: ChatSessionItem['pending_interrupt']
}) {
  const mode = String(
    pendingInterrupt?.billing_mode ?? profile.billing_mode ?? 'CPS'
  ).toUpperCase()
  const isCps = mode === 'CPS'

  const floorVal = pendingInterrupt?.channel_floor_quote ?? (isCps ? 52 : 12)
  const stdVal = pendingInterrupt?.standard_quote ?? (isCps ? 65 : 18)
  const limitVal = pendingInterrupt?.bd_limit_quote ?? (isCps ? 70 : 15.5)
  const rawReq = pendingInterrupt?.requested_rate ?? profile.requested_rate ?? profile.target_quote
  const reqVal = rawReq != null ? Number(rawReq) : null

  const breached =
    reqVal !== null && (isCps ? reqVal > limitVal : reqVal < limitVal)

  // 归一化到 0~100 标尺
  const minScale = isCps ? 45 : 10
  const maxScale = isCps ? 85 : 22
  const toPct = (v: number) => Math.max(4, Math.min(96, ((v - minScale) / (maxScale - minScale)) * 100))

  const unit = (v: number) => (isCps ? `${v}%` : `¥${v}`)

  return (
    <div className='space-y-2.5 rounded-xl border border-border/80 bg-secondary/35 p-3'>
      <div className='flex items-center justify-between text-xs'>
        <span className='font-semibold'>报价红线博弈标尺 ({mode})</span>
        {reqVal !== null ? (
          <Badge variant={breached ? 'destructive' : 'outline'} className='font-num text-[10px]'>
            {breached ? `越界 ${unit(reqVal)}` : `安全 ${unit(reqVal)}`}
          </Badge>
        ) : (
          <span className='text-[11px] text-muted-foreground'>暂未报价</span>
        )}
      </div>

      <div className='relative h-7 pt-2'>
        <div className='h-2 w-full overflow-hidden rounded-full bg-secondary'>
          <div
            className='h-full bg-[var(--brand-sage)]/35'
            style={{
              marginLeft: `${Math.min(toPct(floorVal), toPct(limitVal))}%`,
              width: `${Math.abs(toPct(limitVal) - toPct(floorVal))}%`,
            }}
          />
        </div>
        {/* 成本线 / 标准价 / BD红线 */}
        <div
          className='absolute top-1 h-4 w-0.5 bg-muted-foreground/60'
          style={{ left: `${toPct(floorVal)}%` }}
          title={`成本底线 ${unit(floorVal)}`}
        />
        <div
          className='absolute top-1 h-4 w-0.5 bg-foreground'
          style={{ left: `${toPct(stdVal)}%` }}
          title={`标准刊例 ${unit(stdVal)}`}
        />
        <div
          className='absolute top-1 h-4 w-0.5 bg-amber-500'
          style={{ left: `${toPct(limitVal)}%` }}
          title={`BD红线 ${unit(limitVal)}`}
        />
        {reqVal !== null && (
          <div
            className={`absolute top-0.5 h-4 w-4 -translate-x-1/2 rounded-full border-2 border-white shadow-sm ${
              breached ? 'bg-destructive' : 'bg-[var(--brand-sage)]'
            }`}
            style={{ left: `${toPct(reqVal)}%` }}
            title={`客户诉求 ${unit(reqVal)}`}
          />
        )}
      </div>

      <div className='flex justify-between font-num text-[10px] text-muted-foreground'>
        <span>成本 {unit(floorVal)}</span>
        <span>刊例 {unit(stdVal)}</span>
        <span className='text-amber-600 dark:text-amber-400'>红线 {unit(limitVal)}</span>
      </div>
    </div>
  )
}

function sleepWithAbort(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(new DOMException('Aborted', 'AbortError'))
      return
    }
    const timer = window.setTimeout(() => {
      signal.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    const onAbort = () => {
      window.clearTimeout(timer)
      reject(new DOMException('Aborted', 'AbortError'))
    }
    signal.addEventListener('abort', onAbort, { once: true })
  })
}

async function consumeSseResponse(
  res: Response,
  signal: AbortSignal,
  onEvent: (ev: SseEvent) => void,
  state: { runId: string; lastStreamId: string; terminalReached: boolean },
  onRunDetected?: (runId: string) => void
): Promise<void> {
  if (!res.body) {
    throw new Error('Empty response body')
  }
  const headerRunId = res.headers.get('X-Stream-Run-Id')
  if (headerRunId && !state.runId) {
    state.runId = headerRunId
    onRunDetected?.(headerRunId)
  }

  const reader = res.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''

  while (true) {
    if (signal.aborted) {
      try {
        await reader.cancel()
      } catch {
        // ignore
      }
      return
    }
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const blocks = buffer.split('\n\n')
    buffer = blocks.pop() ?? ''

    for (const block of blocks) {
      const lines = block.split('\n')
      let blockId = ''
      for (const line of lines) {
        if (line.startsWith('id:')) {
          blockId = line.slice(3).trim()
        } else if (line.startsWith('data:')) {
          const raw = line.slice(5).trim()
          if (!raw) continue
          try {
            const ev = JSON.parse(raw) as SseEvent
            const evStreamId = ev.stream_id || blockId
            if (evStreamId) {
              state.lastStreamId = evStreamId
            }
            if (ev.run_id && !state.runId) {
              state.runId = ev.run_id
              onRunDetected?.(ev.run_id)
            }
            onEvent(ev)
            if (ev.type === 'done' || ev.type === 'stopped' || ev.type === 'error') {
              state.terminalReached = true
            }
          } catch {
            // 忽略非 JSON 心跳行
          }
        }
      }
    }
  }
}

interface StreamConnectOptions {
  sessionId: string
  token: string
  signal: AbortSignal
  onEvent: (ev: SseEvent) => void
  onRunDetected?: (runId: string) => void
  onReconnecting?: (attempt: number) => void
  initialUrl?: string
  initialBody?: Record<string, unknown>
  existingRunId?: string
  afterId?: string
}

async function streamWithAutoReconnect({
  sessionId,
  token,
  signal,
  onEvent,
  onRunDetected,
  onReconnecting,
  initialUrl,
  initialBody,
  existingRunId,
  afterId = '0-0',
}: StreamConnectOptions): Promise<{ aborted: boolean }> {
  const state = {
    runId: existingRunId ?? '',
    lastStreamId: afterId,
    terminalReached: false,
  }
  const authHeaders: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {}

  const openAndConsume = async (url: string, init: RequestInit) => {
    const res = await fetch(url, init)
    if (res.status === 409) {
      let conflictRunId = ''
      let conflictMsg = '当前会话正在生成回复中'
      try {
        const body = (await res.json()) as {
          detail?: { active_run_id?: string; message?: string } | string
        }
        if (typeof body.detail === 'object' && body.detail) {
          conflictRunId = body.detail.active_run_id ?? ''
          conflictMsg = body.detail.message ?? conflictMsg
        }
      } catch {
        // ignore JSON parse error
      }
      throw new SessionConflictError(conflictRunId, conflictMsg)
    }
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`)
    }
    await consumeSseResponse(res, signal, onEvent, state, onRunDetected)
  }

  try {
    if (existingRunId) {
      onRunDetected?.(existingRunId)
      const resumeUrl = `/api/v1/chat/sessions/${sessionId}/runs/${existingRunId}/stream?after_id=${encodeURIComponent(state.lastStreamId)}`
      await openAndConsume(resumeUrl, { method: 'GET', headers: authHeaders, signal })
    } else if (initialUrl) {
      await openAndConsume(initialUrl, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...authHeaders,
        },
        body: initialBody ? JSON.stringify(initialBody) : undefined,
        signal,
      })
    }
  } catch (firstErr) {
    if (signal.aborted) return { aborted: true }
    if (firstErr instanceof SessionConflictError) throw firstErr
    if (!state.runId) throw firstErr

    const retryDelays = [600, 1200, 2400]
    let lastErr: unknown = firstErr
    for (let i = 0; i < retryDelays.length; i++) {
      if (signal.aborted) return { aborted: true }
      onReconnecting?.(i + 1)
      try {
        await sleepWithAbort(retryDelays[i], signal)
        const resumeUrl = `/api/v1/chat/sessions/${sessionId}/runs/${state.runId}/stream?after_id=${encodeURIComponent(state.lastStreamId)}`
        await openAndConsume(resumeUrl, { method: 'GET', headers: authHeaders, signal })
        lastErr = null
        break
      } catch (retryErr) {
        if (signal.aborted) return { aborted: true }
        lastErr = retryErr
      }
    }
    if (lastErr) throw lastErr
  }

  if (signal.aborted) return { aborted: true }

  // 若第一次连接（或恢复流）意外提前 EOF 但尚未收到终态事件，则尝试按游标断点续连
  const eofDelays = [400, 900, 1800]
  for (let i = 0; i < eofDelays.length && state.runId && !state.terminalReached; i++) {
    if (signal.aborted) return { aborted: true }
    onReconnecting?.(i + 1)
    try {
      await sleepWithAbort(eofDelays[i], signal)
      const resumeUrl = `/api/v1/chat/sessions/${sessionId}/runs/${state.runId}/stream?after_id=${encodeURIComponent(state.lastStreamId)}`
      await openAndConsume(resumeUrl, { method: 'GET', headers: authHeaders, signal })
    } catch {
      if (signal.aborted) return { aborted: true }
    }
  }

  return { aborted: signal.aborted }
}

export function ChatDesk() {
  const queryClient = useQueryClient()
  const user = useAuthStore((s) => s.auth.user)
  const token = useAuthStore((s) => s.auth.accessToken)
  const isInternal = user?.role !== 'advertiser'

  const [selectedId, setSelectedId] = useState<string>('')
  const [inputText, setInputText] = useState('')
  const [chatSearchInput, setChatSearchInput] = useState('')
  const [debouncedChatQuery, setDebouncedChatQuery] = useState('')
  const [isOnline, setIsOnline] = useState(() =>
    typeof navigator !== 'undefined' ? navigator.onLine : true
  )
  const [sendAs, setSendAs] = useState<'customer' | 'human_bd'>('customer')
  const [approvedRateInput, setApprovedRateInput] = useState('')
  const [supervisorNote, setSupervisorNote] = useState('核心大客户首单特批放行，匹配高ROI私域矩阵')
  const [newTitle, setNewTitle] = useState('蓝鲸短剧 - CPS投放咨询')
  const [newInitMsg, setNewInitMsg] = useState(
    '我们做微短剧，日预算2.5万元，想走短剧CPS分成，你们有哪些流量渠道？标准分佣多少？'
  )
  const [dialogOpen, setDialogOpen] = useState(false)
  const [showRawJson, setShowRawJson] = useState(false)
  const [focusedMessageId, setFocusedMessageId] = useState('')
  const [activeHighlightTerm, setActiveHighlightTerm] = useState('')
  const [scrollNonce, setScrollNonce] = useState(0)

  // 流式对话与断线重连状态
  const [isStreaming, setIsStreaming] = useState(false)
  const [streamingSessionId, setStreamingSessionId] = useState<string>('')
  const [streamKind, setStreamKind] = useState<
    'customer_turn' | 'regenerate' | 'hitl_resume' | 'human_bd' | null
  >(null)
  const [isReattachedStream, setIsReattachedStream] = useState(false)
  const [isStopping, setIsStopping] = useState(false)
  const [optimisticCustomerMsg, setOptimisticCustomerMsg] = useState<ChatMessageItem | null>(null)
  const [streamStageLabel, setStreamStageLabel] = useState('')
  const [streamDraftText, setStreamDraftText] = useState('')
  const [streamTools, setStreamTools] = useState<StreamToolItem[]>([])
  const [liveProfile, setLiveProfile] = useState<Record<string, unknown> | null>(null)
  const [liveIntent, setLiveIntent] = useState<string | null>(null)
  const [liveCitations, setLiveCitations] = useState<ChatSessionItem['rag_citations'] | null>(null)

  const messagesEndRef = useRef<HTMLDivElement | null>(null)
  const messageRowRefs = useRef<Record<string, HTMLDivElement | null>>({})
  const streamAbortRef = useRef<AbortController | null>(null)
  const attachedRunIdRef = useRef<string>('')
  const prevSessionIdRef = useRef<string>('')

  const { data: sessions = [] } = useQuery({
    queryKey: ['chat-sessions'],
    queryFn: async () => (await api.get<ChatSessionItem[]>('/chat/sessions')).data,
    refetchInterval: (query) => (query.state.data?.some((s) => s.has_active_run) ? 2000 : false),
  })

  const activeSessionId = selectedId || sessions[0]?.id || ''

  const { data: detail } = useQuery({
    queryKey: ['chat-messages', activeSessionId],
    enabled: Boolean(activeSessionId),
    queryFn: async () =>
      (
        await api.get<{ session: ChatSessionItem; messages: ChatMessageItem[] }>(
          `/chat/sessions/${activeSessionId}/messages`
        )
      ).data,
  })

  const activeSession = detail?.session
  const isCurrentSessionStreaming = isStreaming && streamingSessionId === activeSessionId

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedChatQuery(chatSearchInput.trim())
    }, 300)
    return () => window.clearTimeout(timer)
  }, [chatSearchInput])

  const { data: chatSearchRes, isFetching: chatSearchFetching } = useQuery({
    queryKey: ['chat-search', debouncedChatQuery, user?.id],
    enabled: debouncedChatQuery.length > 0,
    queryFn: async () =>
      (
        await api.get<ChatSearchResponse>('/chat/messages/search', {
          params: { q: debouncedChatQuery, limit: 30 },
        })
      ).data,
  })

  const groupedSearchHits = useMemo(() => {
    const hits = chatSearchRes?.hits ?? []
    const map = new Map<
      string,
      { session_id: string; session_title: string; hits: ChatSearchHitItem[] }
    >()
    for (const hit of hits) {
      let group = map.get(hit.session_id)
      if (!group) {
        group = {
          session_id: hit.session_id,
          session_title: hit.session_title,
          hits: [],
        }
        map.set(hit.session_id, group)
      }
      group.hits.push(hit)
    }
    return Array.from(map.values())
  }, [chatSearchRes?.hits])

  const clearChatSearch = useCallback(() => {
    setChatSearchInput('')
    setDebouncedChatQuery('')
    setFocusedMessageId('')
    setActiveHighlightTerm('')
  }, [])

  const jumpToMessage = useCallback(
    (sessionId: string, messageId: string, highlightQuery?: string) => {
      setSelectedId(sessionId)
      setFocusedMessageId(messageId)
      setActiveHighlightTerm((highlightQuery ?? debouncedChatQuery).trim())
      setScrollNonce((n) => n + 1)
    },
    [debouncedChatQuery]
  )

  const setMessageRowRef = useCallback((msgId: string, el: HTMLDivElement | null) => {
    if (el) {
      messageRowRefs.current[msgId] = el
    } else {
      delete messageRowRefs.current[msgId]
    }
  }, [])

  useEffect(() => {
    if (focusedMessageId && !isCurrentSessionStreaming) return
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [
    detail?.messages.length,
    focusedMessageId,
    isCurrentSessionStreaming,
    optimisticCustomerMsg?.id,
    streamDraftText,
    streamStageLabel,
  ])

  useEffect(() => {
    if (!focusedMessageId || !activeSessionId) return
    if (detail?.session?.id !== activeSessionId) return
    const targetEl = messageRowRefs.current[focusedMessageId]
    if (!targetEl) return
    const rafId = window.requestAnimationFrame(() => {
      targetEl.scrollIntoView({ behavior: 'smooth', block: 'center' })
    })
    return () => window.cancelAnimationFrame(rafId)
  }, [
    activeSessionId,
    detail?.messages.length,
    detail?.session?.id,
    focusedMessageId,
    scrollNonce,
  ])

  const resetStreamOverlay = useCallback(() => {
    setIsStreaming(false)
    setStreamingSessionId('')
    setStreamKind(null)
    setIsReattachedStream(false)
    setIsStopping(false)
    setOptimisticCustomerMsg(null)
    setStreamStageLabel('')
    setStreamDraftText('')
    setStreamTools([])
    setLiveProfile(null)
    setLiveIntent(null)
    setLiveCitations(null)
    attachedRunIdRef.current = ''
  }, [])

  // 组件卸载时仅中断本地 fetch 读取，后台 Agent 任务在 Redis/AsyncIO 中继续执行
  useEffect(() => {
    return () => {
      streamAbortRef.current?.abort()
    }
  }, [])

  // 切换会话时取消上一个会话的本地读取并清理临时浮层，等待目标会话自动挂载
  useEffect(() => {
    if (prevSessionIdRef.current && prevSessionIdRef.current !== activeSessionId) {
      streamAbortRef.current?.abort()
      streamAbortRef.current = null
      resetStreamOverlay()
    }
    prevSessionIdRef.current = activeSessionId
  }, [activeSessionId, resetStreamOverlay])

  const invalidateAfterStream = useCallback(
    async (targetSessionId: string) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['chat-messages', targetSessionId] }),
        queryClient.invalidateQueries({ queryKey: ['chat-sessions'] }),
        queryClient.invalidateQueries({ queryKey: ['orchestrator-logs'] }),
        queryClient.invalidateQueries({ queryKey: ['notifications'] }),
      ])
    },
    [queryClient]
  )

  // 监听浏览器原生 online / offline 状态：断网警示并在联网瞬间自动同步最新消息与活跃流
  useEffect(() => {
    const handleOffline = () => {
      setIsOnline(false)
      toast.warning('当前浏览器网络连接已断开，后台任务仍会继续完成')
    }
    const handleOnline = () => {
      setIsOnline(true)
      toast.success('网络已恢复，正在同步最新会话与实时流...')
      void queryClient.invalidateQueries({ queryKey: ['chat-sessions'] })
      if (activeSessionId) {
        void queryClient.invalidateQueries({ queryKey: ['chat-messages', activeSessionId] })
      }
    }
    window.addEventListener('offline', handleOffline)
    window.addEventListener('online', handleOnline)
    return () => {
      window.removeEventListener('offline', handleOffline)
      window.removeEventListener('online', handleOnline)
    }
  }, [activeSessionId, queryClient])

  const handleStreamEvent = useCallback((ev: SseEvent) => {
    switch (ev.type) {
      case 'stage':
        setStreamStageLabel(ev.label)
        break
      case 'tool_start':
        setStreamStageLabel(ev.label)
        setStreamTools((prev) => [...prev, { tool: ev.tool, running: true }])
        break
      case 'tool_end':
        setStreamTools((prev) => {
          let targetIdx = -1
          for (let i = prev.length - 1; i >= 0; i--) {
            if (prev[i].tool === ev.tool && prev[i].running) {
              targetIdx = i
              break
            }
          }
          return prev.map((t, idx) =>
            idx === targetIdx ? { ...t, running: false, latency_ms: ev.latency_ms } : t
          )
        })
        break
      case 'clear_draft_tokens':
        setStreamDraftText('')
        break
      case 'token':
        setStreamStageLabel('商务对话 Agent 正在实时生成回复...')
        setStreamDraftText((prev) => prev + ev.delta)
        break
      case 'profile':
        setLiveProfile(ev.extracted_profile)
        setLiveIntent(ev.intent_level)
        break
      case 'citations':
        setLiveCitations(ev.citations)
        break
      case 'done':
        if (ev.mode === 'pending_approval') {
          toast.warning('触发合规底线拦截！LangGraph 状态机已挂起等待主管特批。')
        }
        break
      case 'stopped':
        toast.info('已停止生成，保留当前已输出内容')
        break
      case 'error':
        toast.error(`流式响应异常：${ev.message}`)
        break
    }
  }, [])

  const attachToExistingRun = useCallback(
    async (targetSessionId: string, run: ActiveRunInfo) => {
      if (!targetSessionId || !run.run_id || attachedRunIdRef.current === run.run_id) return
      streamAbortRef.current?.abort()
      const controller = new AbortController()
      streamAbortRef.current = controller
      attachedRunIdRef.current = run.run_id

      setOptimisticCustomerMsg(null)
      setStreamingSessionId(targetSessionId)
      setStreamKind(run.kind)
      setIsReattachedStream(true)
      setIsStopping(false)
      setIsStreaming(true)
      setStreamStageLabel('已自动恢复后台实时生成流，正在同步进度...')
      setStreamDraftText('')
      setStreamTools([])
      setLiveProfile(null)
      setLiveIntent(null)
      setLiveCitations(null)

      try {
        const res = await streamWithAutoReconnect({
          sessionId: targetSessionId,
          existingRunId: run.run_id,
          afterId: '0-0',
          token,
          signal: controller.signal,
          onEvent: handleStreamEvent,
          onReconnecting: (attempt) =>
            setStreamStageLabel(`网络波动，正在自动断点续连（第 ${attempt} 次）...`),
        })
        if (!res.aborted) {
          await invalidateAfterStream(targetSessionId)
        }
      } catch {
        if (!controller.signal.aborted) {
          toast.error('恢复流式连接失败，已为您刷新会话最新状态')
          await invalidateAfterStream(targetSessionId)
        }
      } finally {
        if (!controller.signal.aborted) {
          resetStreamOverlay()
        }
      }
    },
    [handleStreamEvent, invalidateAfterStream, resetStreamOverlay, token]
  )

  // 页面刷新 / 路由切回 / 多标签页检测到 active_run 时自动续接 Redis Stream
  const activeRunId = activeSession?.active_run?.run_id
  const activeRunKind = activeSession?.active_run?.kind
  const activeRunStatus = activeSession?.active_run?.status
  const activeRunStartedAt = activeSession?.active_run?.started_at

  useEffect(() => {
    if (
      activeSessionId &&
      activeRunId &&
      activeRunKind &&
      activeRunStatus &&
      activeRunStartedAt &&
      !isStreaming &&
      attachedRunIdRef.current !== activeRunId
    ) {
      void attachToExistingRun(activeSessionId, {
        run_id: activeRunId,
        kind: activeRunKind,
        status: activeRunStatus,
        started_at: activeRunStartedAt,
      })
    }
  }, [
    activeRunId,
    activeRunKind,
    activeRunStartedAt,
    activeRunStatus,
    activeSessionId,
    attachToExistingRun,
    isStreaming,
  ])

  const runStreamTurn = async (
    targetSessionId: string,
    content: string,
    role: 'customer' | 'human_bd'
  ) => {
    if (!targetSessionId || !content.trim() || isStreaming) return

    setFocusedMessageId('')
    setActiveHighlightTerm('')
    streamAbortRef.current?.abort()
    const controller = new AbortController()
    streamAbortRef.current = controller

    setOptimisticCustomerMsg({
      id: `opt_${Date.now()}`,
      sender_type: role,
      sender_name: role === 'human_bd' ? `${user?.name ?? '商务'} (人工接管)` : '甲方代表',
      content,
      created_at: new Date().toISOString(),
    })
    setStreamingSessionId(targetSessionId)
    setStreamKind(role === 'human_bd' ? 'human_bd' : 'customer_turn')
    setIsReattachedStream(false)
    setIsStopping(false)
    setIsStreaming(true)
    setStreamStageLabel(
      role === 'human_bd' ? '正在发送真人商务回复...' : '调度中枢正在接收消息并规划...'
    )
    setStreamDraftText('')
    setStreamTools([])

    let handedOffToAttach = false
    let receivedRunId = false
    try {
      const res = await streamWithAutoReconnect({
        sessionId: targetSessionId,
        initialUrl: `/api/v1/chat/sessions/${targetSessionId}/messages/stream`,
        initialBody: { content, as_role: role },
        token,
        signal: controller.signal,
        onEvent: handleStreamEvent,
        onRunDetected: (runId) => {
          receivedRunId = true
          attachedRunIdRef.current = runId
        },
        onReconnecting: (attempt) =>
          setStreamStageLabel(`网络波动，正在自动断点续连（第 ${attempt} 次）...`),
      })
      if (!res.aborted) {
        await invalidateAfterStream(targetSessionId)
      }
    } catch (err) {
      if (err instanceof SessionConflictError && err.activeRunId) {
        handedOffToAttach = true
        toast.info('当前会话已有进行中的回复，正在自动同步实时流...')
        attachedRunIdRef.current = ''
        await attachToExistingRun(targetSessionId, {
          run_id: err.activeRunId,
          kind: 'customer_turn',
          status: 'running',
          started_at: new Date().toISOString(),
        })
        return
      }
      if (!controller.signal.aborted) {
        if (!receivedRunId) {
          setInputText((prev) => prev || content)
          toast.error('发送请求未到达服务端，已为您保留输入草稿')
        } else {
          toast.error('流式对话连接中断，已保留后台任务并同步会话状态')
        }
        await invalidateAfterStream(targetSessionId)
      }
    } finally {
      if (!handedOffToAttach && !controller.signal.aborted) {
        resetStreamOverlay()
      }
    }
  }

  const handleSendClick = () => {
    const text = inputText.trim()
    if (!text || !activeSessionId || isStreaming) return
    if (!isOnline) {
      toast.warning('当前网络已断开，已为您保留输入内容，恢复连接后可继续发送')
      return
    }
    setInputText('')
    void runStreamTurn(activeSessionId, text, sendAs)
  }

  const handleStopClick = async () => {
    if (!activeSessionId || !isCurrentSessionStreaming || isStopping) return
    setIsStopping(true)
    setStreamStageLabel('正在请求安全中止生成并保护状态机...')
    try {
      await api.post(`/chat/sessions/${activeSessionId}/stop`)
    } catch {
      toast.error('停止请求发送失败，请稍后重试')
      setIsStopping(false)
    }
  }

  const handleRegenerateClick = async () => {
    if (!activeSessionId || isStreaming) return
    setFocusedMessageId('')
    setActiveHighlightTerm('')
    streamAbortRef.current?.abort()
    const controller = new AbortController()
    streamAbortRef.current = controller

    setOptimisticCustomerMsg(null)
    setStreamingSessionId(activeSessionId)
    setStreamKind('regenerate')
    setIsReattachedStream(false)
    setIsStopping(false)
    setIsStreaming(true)
    setStreamStageLabel('正在重新规划并生成商务回复...')
    setStreamDraftText('')
    setStreamTools([])
    setLiveProfile(null)
    setLiveIntent(null)
    setLiveCitations(null)

    let handedOffToAttach = false
    try {
      const res = await streamWithAutoReconnect({
        sessionId: activeSessionId,
        initialUrl: `/api/v1/chat/sessions/${activeSessionId}/regenerate/stream`,
        initialBody: {},
        token,
        signal: controller.signal,
        onEvent: handleStreamEvent,
        onRunDetected: (runId) => {
          attachedRunIdRef.current = runId
        },
        onReconnecting: (attempt) =>
          setStreamStageLabel(`网络波动，正在自动断点续连（第 ${attempt} 次）...`),
      })
      if (!res.aborted) {
        await invalidateAfterStream(activeSessionId)
      }
    } catch (err) {
      if (err instanceof SessionConflictError && err.activeRunId) {
        handedOffToAttach = true
        toast.info('当前会话已有进行中的回复，正在自动同步实时流...')
        attachedRunIdRef.current = ''
        await attachToExistingRun(activeSessionId, {
          run_id: err.activeRunId,
          kind: 'regenerate',
          status: 'running',
          started_at: new Date().toISOString(),
        })
        return
      }
      if (!controller.signal.aborted) {
        toast.error('重新生成连接中断，正在同步会话状态')
        await invalidateAfterStream(activeSessionId)
      }
    } finally {
      if (!handedOffToAttach && !controller.signal.aborted) {
        resetStreamOverlay()
      }
    }
  }

  const createMutation = useMutation({
    mutationFn: async () => (await api.post('/chat/sessions', { title: newTitle })).data,
    onSuccess: async (res) => {
      const firstMsg = newInitMsg.trim()
      setDialogOpen(false)
      setSelectedId(res.id)
      await queryClient.invalidateQueries({ queryKey: ['chat-sessions'] })
      toast.success('已创建新会话，正在流式唤醒商务对话 Agent...')
      if (firstMsg) {
        await runStreamTurn(res.id, firstMsg, 'customer')
      }
    },
    onError: () => toast.error('创建会话失败'),
  })

  const handleStreamApproval = async (approved: boolean) => {
    if (!activeSessionId || isStreaming) return
    const rateNum = approvedRateInput ? Number(approvedRateInput) : undefined
    streamAbortRef.current?.abort()
    const controller = new AbortController()
    streamAbortRef.current = controller

    setStreamingSessionId(activeSessionId)
    setStreamKind('hitl_resume')
    setIsReattachedStream(false)
    setIsStopping(false)
    setIsStreaming(true)
    setStreamStageLabel('正在提交主管审批并唤醒 LangGraph 状态机...')
    setStreamDraftText('')
    setStreamTools([])

    let handedOffToAttach = false
    try {
      const res = await streamWithAutoReconnect({
        sessionId: activeSessionId,
        initialUrl: `/api/v1/chat/sessions/${activeSessionId}/approve/stream`,
        initialBody: {
          approved,
          approved_rate: rateNum,
          supervisor_note: supervisorNote,
        },
        token,
        signal: controller.signal,
        onEvent: handleStreamEvent,
        onRunDetected: (runId) => {
          attachedRunIdRef.current = runId
        },
        onReconnecting: (attempt) =>
          setStreamStageLabel(`网络波动，正在自动断点续连（第 ${attempt} 次）...`),
      })
      if (!res.aborted) {
        await invalidateAfterStream(activeSessionId)
        toast.success(
          approved
            ? '已通过主管特批，LangGraph Command(resume) 已恢复 Agent 流式回复！'
            : '已驳回超限请求，Agent 已按底线话术还价。'
        )
      }
    } catch (err) {
      if (err instanceof SessionConflictError && err.activeRunId) {
        handedOffToAttach = true
        toast.info('当前会话已有进行中的审批恢复，正在自动同步实时流...')
        attachedRunIdRef.current = ''
        await attachToExistingRun(activeSessionId, {
          run_id: err.activeRunId,
          kind: 'hitl_resume',
          status: 'running',
          started_at: new Date().toISOString(),
        })
        return
      }
      if (!controller.signal.aborted) {
        toast.error('审批恢复流失败，请重试')
        await invalidateAfterStream(activeSessionId)
      }
    } finally {
      if (!handedOffToAttach && !controller.signal.aborted) {
        resetStreamOverlay()
      }
    }
  }

  const modeMutation = useMutation({
    mutationFn: async (mode: 'agent_auto' | 'human_takeover') =>
      (await api.post(`/chat/sessions/${activeSessionId}/mode`, { mode })).data,
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['chat-sessions'] })
      queryClient.invalidateQueries({ queryKey: ['chat-messages', activeSessionId] })
      toast.success(
        res.mode === 'human_takeover' ? '已切换为真人商务接管' : '已交还商务对话 Agent 托管'
      )
    },
  })

  const displayedMessages = [...(detail?.messages ?? [])]
  if (
    isCurrentSessionStreaming &&
    optimisticCustomerMsg &&
    !displayedMessages.some(
      (m) =>
        m.sender_type === optimisticCustomerMsg.sender_type &&
        m.content === optimisticCustomerMsg.content
    )
  ) {
    displayedMessages.push(optimisticCustomerMsg)
  }

  const activeHighlightRegex = useMemo(
    () => buildChatHighlightRegex(activeHighlightTerm),
    [activeHighlightTerm]
  )

  const sessionMatchedIds = useMemo(() => {
    if (!activeHighlightRegex) return []
    const testRegex = new RegExp(activeHighlightRegex.source, 'i')
    return (detail?.messages ?? [])
      .filter((m) => testRegex.test(m.content || ''))
      .map((m) => m.id)
  }, [detail?.messages, activeHighlightRegex])

  const currentMatchIdx = focusedMessageId ? sessionMatchedIds.indexOf(focusedMessageId) : -1

  const handleStepMatch = (direction: 'prev' | 'next') => {
    if (sessionMatchedIds.length === 0) return
    const nextIdx =
      currentMatchIdx === -1
        ? direction === 'next'
          ? 0
          : sessionMatchedIds.length - 1
        : (currentMatchIdx + (direction === 'next' ? 1 : -1) + sessionMatchedIds.length) %
          sessionMatchedIds.length
    setFocusedMessageId(sessionMatchedIds[nextIdx])
    setScrollNonce((n) => n + 1)
  }

  const lastDisplayedMsg = displayedMessages[displayedMessages.length - 1]
  const canRegenerate =
    !isCurrentSessionStreaming &&
    !activeSession?.active_run &&
    activeSession?.mode === 'agent_auto' &&
    Boolean(lastDisplayedMsg) &&
    ((lastDisplayedMsg.sender_type === 'agent' &&
      (lastDisplayedMsg.status === 'stopped' || lastDisplayedMsg.status === 'error')) ||
      lastDisplayedMsg.sender_type === 'customer')

  const effectiveProfile =
    (isCurrentSessionStreaming && liveProfile) || activeSession?.extracted_profile || {}
  const effectiveIntent =
    (isCurrentSessionStreaming && liveIntent) || activeSession?.intent_level || 'B'
  const effectiveCitations =
    (isCurrentSessionStreaming && liveCitations) || activeSession?.rag_citations || []

  const slots = [
    { label: '产品类目', value: effectiveProfile.product_category ? String(effectiveProfile.product_category) : null },
    { label: '结算模式', value: effectiveProfile.billing_mode ? String(effectiveProfile.billing_mode) : null },
    {
      label: '日预算',
      value: effectiveProfile.daily_budget ? `¥${Number(effectiveProfile.daily_budget).toLocaleString()}` : null,
    },
    {
      label: '目标报价',
      value:
        effectiveProfile.target_quote != null
          ? `${effectiveProfile.target_quote}${effectiveProfile.billing_mode === 'CPS' ? '%' : '元'}`
          : effectiveProfile.requested_rate != null
            ? `${effectiveProfile.requested_rate}${effectiveProfile.billing_mode === 'CPS' ? '%' : '元'}`
            : null,
    },
    { label: '考核指标', value: effectiveProfile.kpi_target ? String(effectiveProfile.kpi_target) : null },
  ]
  const filledCount = slots.filter((s) => Boolean(s.value)).length

  return (
    <>
      <AdNexusHeader
        title='智能商务工作台'
        subtitle='商务对话 Agent 实时流式输出 · Milvus 混合RAG查价 · LangGraph 破底价 HITL 特批中断'
        actions={
          <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
            <DialogTrigger asChild>
              <Button size='sm' className='h-8 rounded-lg text-xs' disabled={isStreaming}>
                <Plus className='me-1 h-3.5 w-3.5' />
                模拟新甲方咨询
              </Button>
            </DialogTrigger>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>发起模拟甲方商务咨询</DialogTitle>
              </DialogHeader>
              <div className='space-y-4 py-2'>
                <div className='space-y-1.5'>
                  <Label>客户/会话名称</Label>
                  <Input value={newTitle} onChange={(e) => setNewTitle(e.target.value)} />
                </div>
                <div className='space-y-1.5'>
                  <Label>首轮咨询话术</Label>
                  <Textarea
                    rows={3}
                    value={newInitMsg}
                    onChange={(e) => setNewInitMsg(e.target.value)}
                  />
                </div>
              </div>
              <DialogFooter>
                <Button onClick={() => createMutation.mutate()} disabled={createMutation.isPending}>
                  {createMutation.isPending ? '创建会话中...' : '立即发起并流式回复'}
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
        }
      />

      <Main className='h-[calc(100svh-4.5rem)] min-h-0 pb-3'>
        <div className='grid h-full min-h-0 gap-4 lg:grid-cols-12'>
          {/* 左栏：紧凑会话队列 + ES 全文高亮检索 */}
          <Card className='flex min-h-0 min-w-0 flex-col gap-0 overflow-hidden p-0 lg:col-span-3'>
            <CardHeader className='space-y-2.5 border-b px-4 py-3'>
              <CardTitle className='flex items-center justify-between text-xs font-semibold uppercase tracking-wider text-muted-foreground'>
                <span>商务会话队列</span>
                <span className='font-num'>{sessions.length}</span>
              </CardTitle>
              <div className='relative flex items-center'>
                <Search className='pointer-events-none absolute start-2.5 h-3.5 w-3.5 text-muted-foreground' />
                <Input
                  value={chatSearchInput}
                  onChange={(e) => {
                    const val = e.target.value
                    setChatSearchInput(val)
                    if (!val.trim()) {
                      setFocusedMessageId('')
                      setActiveHighlightTerm('')
                    }
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Escape') {
                      e.preventDefault()
                      clearChatSearch()
                    }
                  }}
                  placeholder='ES 搜历史聊天 (Esc 退出)'
                  className='h-8 rounded-lg pe-7 ps-8 text-xs'
                />
                {chatSearchInput && (
                  <button
                    type='button'
                    onClick={clearChatSearch}
                    className='absolute end-2 text-muted-foreground hover:text-foreground'
                    title='清空搜索并清除定位 (Esc)'
                  >
                    <X className='h-3.5 w-3.5' />
                  </button>
                )}
              </div>
            </CardHeader>
            <div className='min-h-0 flex-1 overflow-y-auto'>
              {debouncedChatQuery ? (
                <div className='divide-y divide-border/70'>
                  <div className='flex items-center justify-between bg-secondary/40 px-4 py-1.5 text-[10.5px] text-muted-foreground'>
                    <span>
                      {chatSearchFetching
                        ? '正在检索...'
                        : `命中 ${groupedSearchHits.length} 个会话 · ${chatSearchRes?.total ?? 0} 条消息`}
                    </span>
                    {chatSearchRes && (
                      <Badge variant='outline' className='font-num px-1.5 py-0 text-[10px]'>
                        {chatSearchRes.engine === 'elasticsearch'
                          ? `ES 8.17 · ${chatSearchRes.took_ms}ms`
                          : 'PG 降级'}
                      </Badge>
                    )}
                  </div>
                  {groupedSearchHits.length === 0 && !chatSearchFetching ? (
                    <div className='px-4 py-8 text-center text-xs text-muted-foreground'>
                      未检索到匹配“{debouncedChatQuery}”的历史聊天记录
                    </div>
                  ) : (
                    groupedSearchHits.map((group) => (
                      <div key={group.session_id} className='bg-background/40'>
                        <div className='flex items-center justify-between gap-2 bg-secondary/45 px-4 py-1.5'>
                          <span className='min-w-0 flex-1 truncate text-[11.5px] font-semibold text-foreground'>
                            {group.session_title}
                          </span>
                          <Badge variant='outline' className='font-num shrink-0 px-1.5 py-0 text-[10px]'>
                            {group.hits.length} 条命中
                          </Badge>
                        </div>
                        <div className='divide-y divide-border/50'>
                          {group.hits.map((hit) => {
                            const isHitFocused = hit.message_id === focusedMessageId
                            return (
                              <button
                                key={hit.message_id}
                                type='button'
                                onClick={() => jumpToMessage(hit.session_id, hit.message_id)}
                                className={`w-full min-w-0 space-y-1 border-s-2 px-4 py-2 text-start transition-colors hover:bg-secondary/60 ${
                                  isHitFocused
                                    ? 'border-s-[var(--brand-clay)] bg-[var(--brand-clay-soft)]/35'
                                    : 'border-s-transparent'
                                }`}
                              >
                                <div className='flex items-center justify-between gap-2'>
                                  <Badge variant='secondary' className='shrink-0 px-1.5 py-0 text-[10px]'>
                                    {hit.sender_type === 'customer'
                                      ? '甲方'
                                      : hit.sender_type === 'agent'
                                        ? 'Agent'
                                        : hit.sender_name}
                                  </Badge>
                                  {isHitFocused && (
                                    <span className='text-[10px] font-medium text-[var(--brand-clay)]'>
                                      当前定位
                                    </span>
                                  )}
                                </div>
                                <p className='line-clamp-2 break-words text-[11px] leading-relaxed text-muted-foreground'>
                                  {parseMarkSegments(hit.highlight).map((seg, sIdx) =>
                                    seg.highlight ? (
                                      <mark
                                        key={sIdx}
                                        className='rounded-xs bg-[var(--brand-clay-soft)] px-0.5 font-medium text-[var(--brand-clay)]'
                                      >
                                        {seg.text}
                                      </mark>
                                    ) : (
                                      <Fragment key={sIdx}>{seg.text}</Fragment>
                                    )
                                  )}
                                </p>
                              </button>
                            )
                          })}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              ) : (
                <div className='divide-y divide-border/70'>
                  {sessions.map((s) => {
                    const meta = MODE_META[s.mode] ?? MODE_META.agent_auto
                    const budget = s.extracted_profile?.daily_budget
                    return (
                      <button
                        key={s.id}
                        type='button'
                        onClick={() => {
                          setSelectedId(s.id)
                          setFocusedMessageId('')
                          setActiveHighlightTerm('')
                        }}
                        className={`w-full min-w-0 space-y-1.5 px-4 py-3 text-start transition-colors hover:bg-secondary/60 ${
                          s.id === activeSessionId ? 'bg-secondary/90' : ''
                        }`}
                      >
                        <div className='flex min-w-0 items-center justify-between gap-2'>
                          <span className='min-w-0 flex-1 truncate text-[13px] font-semibold'>
                            {s.title}
                          </span>
                          <span
                            className={`shrink-0 rounded border px-1.5 py-0.5 font-num text-[10px] font-semibold ${
                              INTENT_STYLE[s.intent_level] ?? INTENT_STYLE.B
                            }`}
                          >
                            {s.intent_level}
                          </span>
                        </div>
                        <div className='flex items-center justify-between text-[11px] text-muted-foreground'>
                          {s.has_active_run || (isStreaming && streamingSessionId === s.id) ? (
                            <span className='inline-flex items-center gap-1.5 font-medium text-[var(--brand-clay)]'>
                              <span className='h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--brand-clay)]' />
                              生成中...
                            </span>
                          ) : (
                            <span className='inline-flex items-center gap-1.5'>
                              <span className={`h-1.5 w-1.5 rounded-full ${meta.dot}`} />
                              {meta.label}
                            </span>
                          )}
                          {budget != null && (
                            <span className='font-num'>¥{Number(budget).toLocaleString()}/日</span>
                          )}
                        </div>
                      </button>
                    )
                  })}
                </div>
              )}
            </div>
          </Card>

          {/* 中栏：Claude 编辑风格对话流 + 可折叠工具链 + 底部悬浮输入坞 */}
          <Card className='flex min-h-0 min-w-0 flex-col gap-0 overflow-hidden p-0 lg:col-span-5'>
            <CardHeader className='flex flex-row items-center justify-between border-b px-4 py-2.5'>
              <div className='min-w-0'>
                <CardTitle className='truncate text-sm font-semibold'>
                  {activeSession?.title ?? '请选择左侧会话'}
                </CardTitle>
              </div>
              {isInternal && activeSession && (
                <Button
                  size='sm'
                  variant={activeSession.mode === 'human_takeover' ? 'default' : 'outline'}
                  className='h-7 rounded-lg text-xs'
                  disabled={isStreaming}
                  onClick={() =>
                    modeMutation.mutate(
                      activeSession.mode === 'human_takeover' ? 'agent_auto' : 'human_takeover'
                    )
                  }
                >
                  <Hand className='me-1 h-3 w-3' />
                  {activeSession.mode === 'human_takeover' ? '交还 AI 托管' : '真人接管'}
                </Button>
              )}
            </CardHeader>

            {!isOnline && (
              <div className='flex items-center gap-2 border-b border-amber-500/35 bg-amber-500/12 px-4 py-2 text-xs text-amber-800 dark:text-amber-300'>
                <WifiOff className='h-3.5 w-3.5 shrink-0' />
                <span>当前网络已断开，恢复后将自动同步后台进度与重连实时流</span>
              </div>
            )}

            {activeHighlightTerm && sessionMatchedIds.length > 0 && (
              <div className='flex shrink-0 items-center justify-between gap-2 border-b border-amber-500/25 bg-amber-500/10 px-4 py-1.5 text-xs'>
                <div className='flex min-w-0 items-center gap-1.5 text-amber-800 dark:text-amber-300'>
                  <FileSearch className='h-3.5 w-3.5 shrink-0' />
                  <strong className='max-w-[96px] truncate font-semibold'>
                    “{activeHighlightTerm}”
                  </strong>
                  <span className='shrink-0'>
                    会话内匹配{' '}
                    <span className='font-num font-semibold'>
                      {currentMatchIdx >= 0 ? currentMatchIdx + 1 : 1} / {sessionMatchedIds.length}
                    </span>{' '}
                    处
                  </span>
                </div>
                <div className='flex shrink-0 items-center gap-1'>
                  <Button
                    type='button'
                    variant='outline'
                    size='sm'
                    disabled={sessionMatchedIds.length <= 1}
                    onClick={() => handleStepMatch('prev')}
                    className='h-6 gap-0.5 rounded-md px-2 text-[11px]'
                  >
                    <ChevronUp className='h-3 w-3' />
                    <span>上一条</span>
                  </Button>
                  <Button
                    type='button'
                    variant='outline'
                    size='sm'
                    disabled={sessionMatchedIds.length <= 1}
                    onClick={() => handleStepMatch('next')}
                    className='h-6 gap-0.5 rounded-md px-2 text-[11px]'
                  >
                    <ChevronDown className='h-3 w-3' />
                    <span>下一条</span>
                  </Button>
                  <Button
                    type='button'
                    variant='ghost'
                    size='sm'
                    onClick={() => {
                      setFocusedMessageId('')
                      setActiveHighlightTerm('')
                    }}
                    className='h-6 rounded-md px-2 text-[11px] text-muted-foreground hover:text-foreground'
                  >
                    清除定位
                  </Button>
                </div>
              </div>
            )}

            <div className='min-h-0 flex-1 overflow-y-auto px-4 py-4'>
              <div className='space-y-4'>
                {displayedMessages.map((m) => {
                  const isCustomer = m.sender_type === 'customer'
                  const isSystem = m.sender_type === 'system'
                  const isFocused = Boolean(focusedMessageId && m.id === focusedMessageId)
                  if (isSystem) {
                    return (
                      <div
                        key={m.id}
                        data-message-id={m.id}
                        ref={(el) => setMessageRowRef(m.id, el)}
                        className={`rounded-lg border px-3 py-2 text-xs text-amber-800 transition-all dark:text-amber-300 ${
                          isFocused
                            ? 'border-[var(--brand-clay)] bg-amber-500/15 ring-2 ring-[var(--brand-clay)]/70'
                            : 'border-amber-500/30 bg-amber-500/8'
                        }`}
                      >
                        <div className='flex items-center justify-between gap-2'>
                          <span className='font-semibold'>[{m.sender_name}] </span>
                          {isFocused && (
                            <Badge className='bg-[var(--brand-clay)] px-1.5 py-0 text-[10px] text-white'>
                              当前定位
                            </Badge>
                          )}
                        </div>
                        <span>{renderTextWithQueryHighlight(m.content, activeHighlightRegex)}</span>
                      </div>
                    )
                  }
                  if (isCustomer) {
                    return (
                      <div
                        key={m.id}
                        data-message-id={m.id}
                        ref={(el) => setMessageRowRef(m.id, el)}
                        className='flex justify-end'
                      >
                        <div
                          className={`max-w-[82%] rounded-2xl bg-[#eae6dc] px-4 py-2.5 text-[13.5px] leading-relaxed text-[#191815] transition-all dark:bg-[#2c2a25] dark:text-[#f2efe9] ${
                            isFocused
                              ? 'ring-2 ring-[var(--brand-clay)] ring-offset-2 ring-offset-background'
                              : ''
                          }`}
                        >
                          {isFocused && (
                            <div className='mb-1 flex justify-end'>
                              <Badge className='bg-[var(--brand-clay)] px-1.5 py-0 text-[10px] text-white'>
                                当前定位
                              </Badge>
                            </div>
                          )}
                          <div className='whitespace-pre-wrap'>
                            {renderTextWithQueryHighlight(m.content, activeHighlightRegex)}
                          </div>
                        </div>
                      </div>
                    )
                  }
                  return (
                    <div
                      key={m.id}
                      data-message-id={m.id}
                      ref={(el) => setMessageRowRef(m.id, el)}
                      className='flex items-start gap-2.5'
                    >
                      <div className='mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-border bg-[var(--brand-clay-soft)] text-[var(--brand-clay)]'>
                        <Bot className='h-3.5 w-3.5' />
                      </div>
                      <div className='min-w-0 flex-1 space-y-2'>
                        <div className='flex items-center gap-2 text-[11px] font-medium text-muted-foreground'>
                          <span>{m.sender_name}</span>
                          {isFocused && (
                            <Badge className='bg-[var(--brand-clay)] px-1.5 py-0 text-[10px] text-white'>
                              当前定位
                            </Badge>
                          )}
                          {m.status === 'stopped' && (
                            <Badge
                              variant='outline'
                              className='border-amber-500/40 bg-amber-500/10 px-1.5 py-0 text-[10px] text-amber-700 dark:text-amber-300'
                            >
                              已手动中止
                            </Badge>
                          )}
                          {m.status === 'error' && (
                            <Badge
                              variant='outline'
                              className='border-destructive/40 bg-destructive/10 px-1.5 py-0 text-[10px] text-destructive'
                            >
                              生成异常中断
                            </Badge>
                          )}
                        </div>
                        {m.tool_calls && m.tool_calls.length > 0 && (
                          <CollapsibleToolStepper tools={m.tool_calls} />
                        )}
                        <div
                          className={`rounded-2xl border px-4 py-3 transition-all ${
                            isFocused
                              ? 'border-[var(--brand-clay)] bg-[var(--brand-clay-soft)]/25 ring-2 ring-[var(--brand-clay)]/75'
                              : 'border-border/75 bg-background/70'
                          }`}
                        >
                          <FormattedChatContent
                            content={m.content}
                            highlightRegex={activeHighlightRegex}
                          />
                        </div>
                      </div>
                    </div>
                  )
                })}

                {/* 流式思考与逐字生成气泡 */}
                {isCurrentSessionStreaming && streamKind !== 'human_bd' && (
                  <div className='flex items-start gap-2.5'>
                    <div className='mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-[var(--brand-clay)]/40 bg-[var(--brand-clay-soft)] text-[var(--brand-clay)]'>
                      <Bot className='h-3.5 w-3.5 animate-pulse' />
                    </div>
                    <div className='min-w-0 flex-1 space-y-2 rounded-2xl border border-[var(--brand-clay)]/35 bg-background p-3.5 shadow-xs'>
                      <div className='flex flex-wrap items-center justify-between gap-2'>
                        <div className='flex items-center gap-1.5 text-xs font-medium text-[var(--brand-clay)]'>
                          <Loader2 className='h-3.5 w-3.5 animate-spin' />
                          <span>{streamStageLabel || '商务对话 Agent 正在处理...'}</span>
                        </div>
                        {isReattachedStream && (
                          <Badge
                            variant='outline'
                            className='gap-1 border-[var(--brand-sage)]/40 bg-[var(--brand-sage-soft)] px-1.5 py-0 text-[10px] text-[var(--brand-sage)]'
                          >
                            <Wifi className='h-2.5 w-2.5' />
                            断线已续连
                          </Badge>
                        )}
                      </div>

                      {streamTools.length > 0 && (
                        <div className='flex flex-wrap gap-1.5'>
                          {streamTools.map((tc, idx) => (
                            <Badge
                              key={`${tc.tool}-${idx}`}
                              variant={tc.running ? 'default' : 'secondary'}
                              className='font-num text-[10px]'
                            >
                              {tc.running ? (
                                <Sparkles className='me-1 h-2.5 w-2.5 animate-spin' />
                              ) : (
                                <Wrench className='me-1 h-2.5 w-2.5' />
                              )}
                              {tc.tool}
                              {tc.latency_ms != null ? ` · ${tc.latency_ms}ms` : ''}
                            </Badge>
                          ))}
                        </div>
                      )}

                      {streamDraftText && (
                        <div className='pt-1'>
                          <FormattedChatContent content={streamDraftText} />
                          <span className='ms-0.5 inline-block h-3.5 w-1.5 animate-pulse bg-[var(--brand-clay)] align-middle' />
                        </div>
                      )}
                    </div>
                  </div>
                )}

                {/* LangGraph interrupt() 主管特批工单卡 */}
                {isInternal &&
                  !isCurrentSessionStreaming &&
                  activeSession?.mode === 'pending_approval' &&
                  activeSession.pending_interrupt && (
                    <div className='space-y-3 rounded-xl border border-amber-500/45 bg-amber-500/5 p-4'>
                      <div className='flex items-center gap-2 text-xs font-semibold text-amber-700 dark:text-amber-300'>
                        <ShieldAlert className='h-4 w-4' />
                        LangGraph HITL 特批工单 · 状态机已冻结等待决策
                      </div>
                      <p className='text-xs leading-relaxed text-muted-foreground'>
                        {activeSession.pending_interrupt.reason}
                      </p>
                      <div className='grid grid-cols-2 gap-2.5 text-xs'>
                        <div className='space-y-1'>
                          <Label className='text-[11px]'>
                            特批执行价（默认 {activeSession.pending_interrupt.requested_rate}）
                          </Label>
                          <Input
                            className='h-8 font-num text-xs'
                            placeholder={String(activeSession.pending_interrupt.requested_rate ?? '')}
                            value={approvedRateInput}
                            onChange={(e) => setApprovedRateInput(e.target.value)}
                          />
                        </div>
                        <div className='space-y-1'>
                          <Label className='text-[11px]'>审批批注</Label>
                          <Input
                            className='h-8 text-xs'
                            value={supervisorNote}
                            onChange={(e) => setSupervisorNote(e.target.value)}
                          />
                        </div>
                      </div>
                      <div className='flex gap-2'>
                        <Button
                          size='sm'
                          className='h-8 text-xs'
                          onClick={() => void handleStreamApproval(true)}
                          disabled={isStreaming}
                        >
                          <CheckCircle2 className='me-1 h-3.5 w-3.5' />
                          批准并恢复 Agent
                        </Button>
                        <Button
                          size='sm'
                          variant='destructive'
                          className='h-8 text-xs'
                          onClick={() => void handleStreamApproval(false)}
                          disabled={isStreaming}
                        >
                          <XCircle className='me-1 h-3.5 w-3.5' />
                          驳回超限请求
                        </Button>
                      </div>
                    </div>
                  )}

                {/* 中止/异常/孤立轮次的一键重新生成 */}
                {canRegenerate && (
                  <div className='flex items-center justify-start ps-9'>
                    <Button
                      size='sm'
                      variant='outline'
                      className='h-7 gap-1.5 rounded-lg text-xs text-muted-foreground hover:text-foreground'
                      onClick={() => void handleRegenerateClick()}
                    >
                      <RotateCcw className='h-3 w-3' />
                      重新生成
                    </Button>
                  </div>
                )}

                <div ref={messagesEndRef} />
              </div>
            </div>

            {/* 悬浮一体式输入坞 */}
            <div className='border-t bg-background/60 p-3'>
              <div className='rounded-2xl border border-input bg-card p-2 shadow-xs transition-colors focus-within:border-[var(--brand-clay)]'>
                <Input
                  className='border-0 bg-transparent px-2 text-sm shadow-none focus-visible:ring-0'
                  placeholder={
                    isStreaming
                      ? 'Agent 正在流式处理当前对话，请稍候...'
                      : sendAs === 'customer'
                        ? '模拟甲方提问（如：如果日耗3万，CPS能不能给到75%？）'
                        : '输入真人商务回复内容...'
                  }
                  value={inputText}
                  disabled={isStreaming}
                  onChange={(e) => setInputText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.nativeEvent.isComposing && inputText.trim()) {
                      handleSendClick()
                    }
                  }}
                />
                <div className='mt-1.5 flex items-center justify-between px-1'>
                  {isInternal ? (
                    <div className='inline-flex rounded-lg bg-secondary p-0.5 text-[11px]'>
                      <button
                        type='button'
                        onClick={() => setSendAs('customer')}
                        className={`rounded-md px-2 py-0.5 font-medium transition-colors ${
                          sendAs === 'customer'
                            ? 'bg-card text-foreground shadow-xs'
                            : 'text-muted-foreground hover:text-foreground'
                        }`}
                      >
                        扮演甲方测试
                      </button>
                      <button
                        type='button'
                        onClick={() => setSendAs('human_bd')}
                        className={`rounded-md px-2 py-0.5 font-medium transition-colors ${
                          sendAs === 'human_bd'
                            ? 'bg-card text-foreground shadow-xs'
                            : 'text-muted-foreground hover:text-foreground'
                        }`}
                      >
                        真人商务回复
                      </button>
                    </div>
                  ) : (
                    <span className='text-[11px] text-muted-foreground'>回车立即发送</span>
                  )}

                  {isCurrentSessionStreaming && streamKind !== 'human_bd' ? (
                    <Button
                      size='sm'
                      variant='destructive'
                      className='h-8 gap-1 rounded-xl px-2.5 text-xs'
                      onClick={() => void handleStopClick()}
                      disabled={isStopping}
                      title='停止生成'
                    >
                      {isStopping ? (
                        <Loader2 className='h-3.5 w-3.5 animate-spin' />
                      ) : (
                        <Square className='h-3 w-3 fill-current' />
                      )}
                      停止生成
                    </Button>
                  ) : (
                    <Button
                      size='icon'
                      className='h-8 w-8 rounded-xl bg-[var(--brand-clay)] text-white hover:bg-[var(--brand-clay)]/90'
                      onClick={handleSendClick}
                      disabled={!inputText.trim() || isStreaming || !activeSessionId}
                    >
                      {isStreaming ? (
                        <Loader2 className='h-4 w-4 animate-spin' />
                      ) : (
                        <Send className='h-3.5 w-3.5' />
                      )}
                    </Button>
                  )}
                </div>
              </div>
            </div>
          </Card>

          {/* 右栏：商务情报看板（5维槽位 + 报价红线标尺 + Milvus 置信度条） */}
          <Card className='flex min-h-0 min-w-0 flex-col gap-0 overflow-hidden p-0 lg:col-span-4'>
            <CardHeader className='flex flex-row items-center justify-between border-b px-4 py-2.5'>
              <CardTitle className='text-xs font-semibold uppercase tracking-wider text-muted-foreground'>
                商务情报看板
              </CardTitle>
              <div className='flex items-center gap-2'>
                <span
                  className={`rounded border px-1.5 py-0.5 font-num text-[10px] font-semibold ${
                    INTENT_STYLE[effectiveIntent] ?? INTENT_STYLE.B
                  }`}
                >
                  {effectiveIntent} 级意向
                </span>
                <button
                  type='button'
                  onClick={() => setShowRawJson((v) => !v)}
                  className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium transition-colors ${
                    showRawJson
                      ? 'border-foreground bg-foreground text-background'
                      : 'border-border text-muted-foreground hover:text-foreground'
                  }`}
                  title='切换查看原始结构化 JSON'
                >
                  <Code2 className='h-3 w-3' />
                  RAW
                </button>
              </div>
            </CardHeader>

            <div className='min-h-0 flex-1 space-y-4 overflow-y-auto p-4'>
              {showRawJson ? (
                <pre className='overflow-x-auto rounded-xl border bg-muted/60 p-3 font-num text-xs leading-relaxed'>
                  {JSON.stringify(effectiveProfile, null, 2)}
                </pre>
              ) : (
                <>
                  {/* 1. 五维需求槽位 */}
                  <div className='space-y-2'>
                    <div className='flex items-center justify-between text-xs'>
                      <span className='font-semibold'>五维需求采集进度</span>
                      <span className='font-num text-muted-foreground'>{filledCount} / 5</span>
                    </div>
                    <div className='h-1.5 w-full overflow-hidden rounded-full bg-secondary'>
                      <div
                        className='h-full rounded-full bg-[var(--brand-clay)] transition-all duration-300'
                        style={{ width: `${(filledCount / 5) * 100}%` }}
                      />
                    </div>
                    <div className='grid grid-cols-2 gap-2 pt-1'>
                      {slots.map((slot, idx) => (
                        <div
                          key={slot.label}
                          className={`rounded-lg border px-2.5 py-2 text-xs ${
                            idx === 4 ? 'col-span-2' : ''
                          } ${
                            slot.value
                              ? 'border-border bg-background'
                              : 'border-dashed border-border/70 bg-muted/20 opacity-65'
                          }`}
                        >
                          <div className='text-[10px] text-muted-foreground'>{slot.label}</div>
                          <div className='mt-0.5 truncate font-num font-semibold'>
                            {slot.value ?? '待采集'}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* 2. 报价红线博弈标尺 */}
                  <PriceGuardrailMeter
                    profile={effectiveProfile}
                    pendingInterrupt={activeSession?.pending_interrupt ?? null}
                  />
                </>
              )}

              {/* 3. Milvus 检索置信度溯源 */}
              <div className='space-y-2 pt-1'>
                <div className='flex items-center justify-between text-xs'>
                  <span className='flex items-center gap-1.5 font-semibold'>
                    <FileSearch className='h-3.5 w-3.5 text-[var(--brand-clay)]' />
                    Milvus 混合检索溯源
                  </span>
                  <span className='font-num text-[10px] text-muted-foreground'>
                    bge-m3 + BM25 → Rerank
                  </span>
                </div>

                {effectiveCitations.length === 0 ? (
                  <p className='rounded-xl border border-dashed p-3 text-xs text-muted-foreground'>
                    提问渠道矩阵、结算核减、S2S 回调政策后，将自动展示混合检索与精排相关性打分。
                  </p>
                ) : (
                  effectiveCitations.map((cit, i) => {
                    const confPct =
                      cit.rerank_score != null
                        ? Math.min(100, Math.max(1, Math.round(cit.rerank_score * 1000) / 10))
                        : Math.min(100, Math.round((cit.rrf_score ?? 0.03) * 2000))
                    return (
                      <div key={i} className='space-y-2 rounded-xl border bg-background/70 p-3 text-xs'>
                        <div className='flex min-w-0 items-center justify-between gap-2'>
                          <span className='min-w-0 flex-1 truncate font-semibold'>
                            {cit.doc_title}
                          </span>
                          <span className='font-num shrink-0 text-[11px] font-semibold text-[var(--brand-clay)]'>
                            {cit.rerank_score != null
                              ? `${confPct}%`
                              : `RRF ${cit.rrf_score ?? '-'}`}
                          </span>
                        </div>
                        <div className='h-1 w-full overflow-hidden rounded-full bg-secondary'>
                          <div
                            className='h-full rounded-full bg-[var(--brand-clay)]'
                            style={{ width: `${confPct}%` }}
                          />
                        </div>
                        <p className='line-clamp-2 text-[11px] leading-relaxed text-muted-foreground'>
                          {cit.content}
                        </p>
                      </div>
                    )
                  })
                )}
              </div>
            </div>
          </Card>
        </div>
      </Main>
    </>
  )
}
