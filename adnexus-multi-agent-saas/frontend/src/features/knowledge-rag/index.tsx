import { Fragment, useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowUpRight,
  BookOpenText,
  CheckCircle2,
  Cpu,
  Database,
  FileText,
  FileUp,
  GitCompare,
  Layers,
  Loader2,
  Lock,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
} from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/auth-store'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { AdNexusHeader } from '@/components/layout/adnexus-header'
import { Main } from '@/components/layout/main'
import { ChunkInspectorDrawer } from './chunk-drawer'
import { DocEditorDialog } from './doc-editor-dialog'
import {
  MODE_OPTIONS,
  parseMarkSegments,
  splitHighlightedSegments,
  type CompareResponse,
  type DiagnosticHit,
  type KnowledgeDocItem,
  type KnowledgeOverviewResponse,
  type RetrievalMode,
  type RetrieveResponse,
} from './types'

function GroundedAnswerRenderer({
  content,
  hitsCount,
  onClickCitation,
}: {
  content: string
  hitsCount: number
  onClickCitation: (idx: number) => void
}) {
  const lines = content.split('\n')

  function renderInline(line: string): React.ReactNode[] {
    const tokens = line.split(/(\[\d+\]|\*\*[^*]+\*\*|`[^`]+`)/g)
    return tokens.map((part, i) => {
      if (!part) return null
      const citeMatch = part.match(/^\[(\d+)\]$/)
      if (citeMatch) {
        const citeNum = Number(citeMatch[1])
        const valid = citeNum >= 1 && citeNum <= hitsCount
        return (
          <button
            key={i}
            type='button'
            disabled={!valid}
            onClick={() => valid && onClickCitation(citeNum - 1)}
            title={valid ? `点击高亮右侧切片 #${citeNum}` : undefined}
            className={cn(
              'font-num mx-0.5 inline-flex h-4.5 min-w-5 items-center justify-center rounded px-1 text-[10.5px] font-semibold transition-colors',
              valid
                ? 'cursor-pointer bg-[var(--brand-clay-soft)] text-[var(--brand-clay)] hover:bg-[var(--brand-clay)] hover:text-white'
                : 'bg-muted text-muted-foreground'
            )}
          >
            {part}
          </button>
        )
      }
      if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
        return (
          <strong key={i} className='font-semibold text-foreground'>
            {part.slice(2, -2)}
          </strong>
        )
      }
      if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
        return (
          <code
            key={i}
            className='font-num rounded bg-secondary px-1 py-0.5 text-[11.5px] text-foreground'
          >
            {part.slice(1, -1)}
          </code>
        )
      }
      return <Fragment key={i}>{part}</Fragment>
    })
  }

  return (
    <div className='space-y-1.5 text-[13px] leading-relaxed text-foreground/95'>
      {lines.map((line, idx) => {
        const trimmed = line.trim()
        if (!trimmed) return <div key={idx} className='h-1' />
        if (trimmed.startsWith('### ')) {
          return (
            <h4 key={idx} className='pt-1 text-xs font-semibold text-foreground'>
              {renderInline(trimmed.slice(4))}
            </h4>
          )
        }
        if (trimmed.startsWith('## ')) {
          return (
            <h3 key={idx} className='pt-1.5 text-[13.5px] font-semibold text-foreground'>
              {renderInline(trimmed.slice(3))}
            </h3>
          )
        }
        if (trimmed.startsWith('- ') || trimmed.startsWith('* ')) {
          return (
            <div key={idx} className='flex items-start gap-2 ps-1'>
              <span className='mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--brand-clay)]' />
              <span className='min-w-0 flex-1 break-words'>{renderInline(trimmed.slice(2))}</span>
            </div>
          )
        }
        return (
          <p key={idx} className='break-words'>
            {renderInline(trimmed)}
          </p>
        )
      })}
    </div>
  )
}

function HitConfidenceBar({ hit }: { hit: DiagnosticHit }) {
  const pct =
    hit.rerank_score != null
      ? Math.min(100, Math.max(2, Math.round(hit.rerank_score * 1000) / 10))
      : hit.rrf_score > 0
        ? Math.min(100, Math.max(4, Math.round(hit.rrf_score * 2400)))
        : hit.dense_score != null
          ? Math.min(100, Math.max(4, Math.round(hit.dense_score * 100)))
          : 55
  return (
    <div className='h-1.5 w-full overflow-hidden rounded-full bg-secondary'>
      <div
        className='h-full rounded-full bg-[var(--brand-clay)] transition-all duration-300'
        style={{ width: `${pct}%` }}
      />
    </div>
  )
}

export function KnowledgeRagPage() {
  const user = useAuthStore((s) => s.auth.user)
  return (
    <KnowledgeRagWorkspace
      key={`${user?.role ?? 'anon'}-${user?.tenant_id ?? 'default'}`}
      userRole={user?.role}
      tenantId={user?.tenant_id}
    />
  )
}

function KnowledgeRagWorkspace({
  userRole,
  tenantId,
}: {
  userRole?: string
  tenantId?: string
}) {
  const queryClient = useQueryClient()

  const { data: overview, isLoading: overviewLoading } = useQuery({
    queryKey: ['knowledge-overview', userRole, tenantId],
    queryFn: async () => (await api.get<KnowledgeOverviewResponse>('/knowledge/overview')).data,
  })

  const [activeTab, setActiveTab] = useState<'playground' | 'ablation' | 'corpus'>('playground')
  const [query, setQuery] = useState(() =>
    userRole === 'advertiser'
      ? '微信小程序短剧 CPS 支付回传 HMAC 签名怎么算？高点击 0 转化怎么排查？'
      : 'CTIT 小于 3 秒怎么拦截？核减率超 15% 的 72 小时仲裁流程是什么？'
  )
  const [mode, setMode] = useState<RetrievalMode>('hybrid_rerank')
  const [topK, setTopK] = useState('5')
  const [categoryFilter, setCategoryFilter] = useState('all')
  const [qaEnabled, setQaEnabled] = useState(true)

  const [retrievalResult, setRetrievalResult] = useState<RetrieveResponse | null>(null)
  const [qaAnswer, setQaAnswer] = useState('')
  const [qaStreaming, setQaStreaming] = useState(false)
  const [qaMeta, setQaMeta] = useState<{
    model_used: string
    generation_ms: number
    total_ms: number
  } | null>(null)
  const [highlightedHitIdx, setHighlightedHitIdx] = useState<number | null>(null)
  const hitCardRefs = useRef<Record<number, HTMLDivElement | null>>({})
  const sseAbortRef = useRef<AbortController | null>(null)

  const [compareResult, setCompareResult] = useState<CompareResponse | null>(null)

  const [corpusSearch, setCorpusSearch] = useState('')
  const [corpusCategory, setCorpusCategory] = useState('all')
  const [corpusVisibility, setCorpusVisibility] = useState<'all' | 'internal' | 'public'>('all')
  const [inspectDocId, setInspectDocId] = useState<string | null>(null)
  const [editorOpen, setEditorOpen] = useState(false)
  const [editorUploadMode, setEditorUploadMode] = useState(false)
  const [editingDoc, setEditingDoc] = useState<KnowledgeDocItem | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<KnowledgeDocItem | null>(null)

  const isInternal = overview?.is_internal ?? userRole !== 'advertiser'

  useEffect(() => {
    return () => {
      sseAbortRef.current?.abort()
    }
  }, [])

  const retrieveMutation = useMutation({
    mutationFn: async (targetQuery?: string) =>
      (
        await api.post<RetrieveResponse>('/knowledge/retrieve', {
          query: (targetQuery ?? query).trim(),
          mode,
          top_k: Number(topK) || 5,
          category: categoryFilter === 'all' ? null : categoryFilter,
        })
      ).data,
    onSuccess: (res) => {
      setRetrievalResult(res)
      setHighlightedHitIdx(null)
      queryClient.invalidateQueries({ queryKey: ['orchestrator-overview'] })
    },
    onError: () => toast.error('检索执行失败，请检查 Milvus 服务状态'),
  })

  const compareMutation = useMutation({
    mutationFn: async (targetQuery?: string) =>
      (
        await api.post<CompareResponse>('/knowledge/compare', {
          query: (targetQuery ?? query).trim(),
          top_k: 3,
          category: categoryFilter === 'all' ? null : categoryFilter,
        })
      ).data,
    onSuccess: (res) => setCompareResult(res),
    onError: () => toast.error('四路消融对比失败'),
  })

  const rebuildMutation = useMutation({
    mutationFn: async () => (await api.post('/knowledge/rebuild-index')).data,
    onSuccess: (res) => {
      toast.success(
        `已完成 ${res.rebuilt_docs} 篇文档、${res.total_chunks} 个切片重建（${res.embed_source}）`
      )
      queryClient.invalidateQueries({ queryKey: ['knowledge-overview'] })
    },
    onError: () => toast.error('索引重建失败'),
  })

  const resyncDocMutation = useMutation({
    mutationFn: async (docId: string) =>
      (await api.post(`/knowledge/documents/${docId}/resync`)).data,
    onSuccess: (res) => {
      toast.success(`已重新切分为 ${res.chunk_count} 个切片并写入 Milvus`)
      queryClient.invalidateQueries({ queryKey: ['knowledge-overview'] })
    },
    onError: () => toast.error('切片重同步失败'),
  })

  const deleteDocMutation = useMutation({
    mutationFn: async (docId: string) =>
      (await api.delete(`/knowledge/documents/${docId}`)).data,
    onSuccess: () => {
      toast.success('文档及 Milvus 对应切片已删除')
      setDeleteTarget(null)
      queryClient.invalidateQueries({ queryKey: ['knowledge-overview'] })
    },
    onError: () => toast.error('删除文档失败'),
  })

  async function runGroundedQaStream(targetQuery?: string) {
    const q = (targetQuery ?? query).trim()
    if (!q) return
    sseAbortRef.current?.abort()
    const controller = new AbortController()
    sseAbortRef.current = controller

    setQaStreaming(true)
    setQaAnswer('')
    setQaMeta(null)
    setHighlightedHitIdx(null)

    try {
      const token = useAuthStore.getState().auth.accessToken
      const resp = await fetch('/api/v1/knowledge/qa/stream', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          query: q,
          mode,
          top_k: Number(topK) || 5,
          category: categoryFilter === 'all' ? null : categoryFilter,
        }),
        signal: controller.signal,
      })
      if (!resp.ok || !resp.body) {
        throw new Error(`HTTP ${resp.status}`)
      }

      const reader = resp.body.getReader()
      const decoder = new TextDecoder('utf-8')
      let buffer = ''

      while (true) {
        const { value, done } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        const lines = buffer.split('\n')
        buffer = lines.pop() ?? ''

        for (const rawLine of lines) {
          const line = rawLine.trim()
          if (!line.startsWith('data:')) continue
          const jsonStr = line.slice(5).trim()
          if (!jsonStr) continue
          const ev = JSON.parse(jsonStr) as {
            type: string
            data?: RetrieveResponse
            delta?: string
            model_used?: string
            generation_ms?: number
            total_ms?: number
            message?: string
          }
          if (ev.type === 'retrieval' && ev.data) {
            setRetrievalResult(ev.data)
          } else if (ev.type === 'token' && ev.delta) {
            setQaAnswer((prev) => prev + ev.delta)
          } else if (ev.type === 'reset') {
            setQaAnswer('')
          } else if (ev.type === 'done') {
            setQaMeta({
              model_used: ev.model_used || 'deepseek-chat',
              generation_ms: ev.generation_ms ?? 0,
              total_ms: ev.total_ms ?? 0,
            })
            queryClient.invalidateQueries({ queryKey: ['orchestrator-overview'] })
          } else if (ev.type === 'error') {
            toast.error(ev.message || '流式问答异常')
          }
        }
      }
    } catch (err) {
      if ((err as Error)?.name !== 'AbortError') {
        toast.error('RAG 流式问答请求中断')
      }
    } finally {
      setQaStreaming(false)
    }
  }

  function handleRunPlayground(overrideQuery?: string) {
    const q = (overrideQuery ?? query).trim()
    if (!q) return
    if (qaEnabled) {
      void runGroundedQaStream(q)
    } else {
      setQaAnswer('')
      setQaMeta(null)
      retrieveMutation.mutate(q)
    }
  }

  function handleCitationClick(hitIdx: number) {
    setHighlightedHitIdx(hitIdx)
    const el = hitCardRefs.current[hitIdx]
    el?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }

  const pipeline = overview?.pipeline_info
  const docs = overview?.documents ?? []
  const filteredDocs = docs.filter((d) => {
    if (corpusCategory !== 'all' && d.category !== corpusCategory) return false
    if (isInternal && corpusVisibility !== 'all' && d.visibility !== corpusVisibility) return false
    if (corpusSearch.trim()) {
      const needle = corpusSearch.trim().toLowerCase()
      return (
        d.title.toLowerCase().includes(needle) ||
        d.category.toLowerCase().includes(needle) ||
        d.content.toLowerCase().includes(needle)
      )
    }
    return true
  })

  const isRunningSearch = retrieveMutation.isPending || qaStreaming
  const timings = retrievalResult?.timings
  const genMs = qaMeta?.generation_ms ?? 0
  const waterfallTotal = Math.max(
    1,
    (timings?.embed_ms ?? 0) + (timings?.recall_ms ?? 0) + (timings?.rerank_ms ?? 0) + genMs
  )

  return (
    <>
      <AdNexusHeader
        title='知识库与混合 RAG 中心'
        subtitle='Milvus 3.0 Dense + 中文 BM25 双路混合检索 · bge-reranker-v2-m3 精排 · 四路消融对比与流式溯源问答'
        actions={
          isInternal ? (
            <div className='hidden shrink-0 items-center gap-2 md:flex'>
              <Button
                variant='outline'
                size='sm'
                className='whitespace-nowrap'
                onClick={() => {
                  setEditingDoc(null)
                  setEditorUploadMode(true)
                  setEditorOpen(true)
                }}
              >
                <Plus className='me-1.5 h-3.5 w-3.5' />
                新建 / 导入
              </Button>
              <Button
                size='sm'
                variant='secondary'
                className='whitespace-nowrap'
                disabled={rebuildMutation.isPending}
                onClick={() => rebuildMutation.mutate()}
              >
                <RefreshCw
                  className={cn('me-1.5 h-3.5 w-3.5', rebuildMutation.isPending && 'animate-spin')}
                />
                重建索引
              </Button>
            </div>
          ) : (
            <Badge variant='outline' className='shrink-0 whitespace-nowrap border-amber-500/35 bg-amber-500/10 text-amber-800 dark:text-amber-300'>
              <Lock className='me-1 h-3 w-3' />
              甲方自助只读知识库
            </Badge>
          )
        }
      />

      <Main className='space-y-5'>
        {!isInternal && (
          <div className='flex items-start gap-3 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-xs text-amber-900 dark:text-amber-200'>
            <ShieldAlert className='mt-0.5 h-4 w-4 shrink-0 text-amber-600' />
            <div className='space-y-0.5'>
              <div className='font-semibold'>
                当前为甲方自助知识库只读视角（可见性策略自动隔离）
              </div>
              <p className='text-[11.5px] opacity-90'>
                已自动屏蔽内部刊例底价、KA 返点细则与风控仲裁红线等内部机密文档，仅开放《S2S 技术对接指南》《微信小程序短剧联调》《渠道矩阵》等公开文档的查阅与 RAG 问答。
              </p>
            </div>
          </div>
        )}

        {/* 4 Architecture & Corpus KPI Cards */}
        <div className='grid gap-4 sm:grid-cols-2 lg:grid-cols-4'>
          <Card>
            <CardHeader className='pb-2'>
              <CardDescription className='flex items-center justify-between text-xs'>
                <span>Milvus 3.0 ⊕ ES 8.17 双索引</span>
                <Database className='h-3.5 w-3.5 text-[var(--brand-clay)]' />
              </CardDescription>
              <CardTitle className='font-num text-[15.5px] font-semibold leading-snug'>
                {pipeline?.embedding_dim ?? 1024}d HNSW + ES 倒排
              </CardTitle>
            </CardHeader>
            <CardContent className='space-y-1 font-num text-[11px] text-muted-foreground'>
              <div>
                Milvus: {pipeline?.milvus_row_count ?? 0} 实体 ·{' '}
                {pipeline?.collection_name ?? 'ad_knowledge_base'}
              </div>
              <div className='flex items-center gap-1.5'>
                <span
                  className={cn(
                    'h-1.5 w-1.5 rounded-full',
                    pipeline?.es_online ? 'bg-[var(--brand-sage)]' : 'bg-amber-500'
                  )}
                />
                <span>
                  {pipeline?.es_online
                    ? `ES ${pipeline.es_version ?? '8.17'} 在线 · ${pipeline.es_doc_count ?? 0} 切片 (Title^3)`
                    : 'ES 离线（自动降级 Milvus BM25）'}
                </span>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className='pb-2'>
              <CardDescription className='flex items-center justify-between text-xs'>
                <span>稠密向量引擎</span>
                <Cpu className='h-3.5 w-3.5 text-[var(--brand-sage)]' />
              </CardDescription>
              <CardTitle className='font-num text-[15.5px] font-semibold leading-snug break-all'>
                {pipeline?.embedding_model ?? 'BAAI/bge-m3'}
              </CardTitle>
            </CardHeader>
            <CardContent className='flex items-center gap-1.5 text-[11px]'>
              <span
                className={cn(
                  'h-1.5 w-1.5 rounded-full',
                  pipeline?.siliconflow_configured ? 'bg-[var(--brand-sage)]' : 'bg-amber-500'
                )}
              />
              <span className='text-muted-foreground'>
                {pipeline?.siliconflow_configured ? 'SiliconFlow 在线向量化' : '确定性本地向量降级'}
              </span>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className='pb-2'>
              <CardDescription className='flex items-center justify-between text-xs'>
                <span>Cross-Encoder 精排</span>
                <Sparkles className='h-3.5 w-3.5 text-[var(--brand-clay)]' />
              </CardDescription>
              <CardTitle className='font-num text-[15.5px] font-semibold leading-snug break-all'>
                {pipeline?.rerank_model ?? 'BAAI/bge-reranker-v2-m3'}
              </CardTitle>
            </CardHeader>
            <CardContent className='font-num text-[11px] text-muted-foreground'>
              RRF (k=60) 双路粗排 → 二阶段精排打分
            </CardContent>
          </Card>

          <Card>
            <CardHeader className='pb-2'>
              <CardDescription className='flex items-center justify-between text-xs'>
                <span>当前可见语料规模</span>
                <Layers className='h-3.5 w-3.5 text-[var(--brand-sage)]' />
              </CardDescription>
              <CardTitle className='font-num text-[15.5px] font-semibold leading-snug'>
                {pipeline?.total_docs ?? docs.length} 篇文档 · {pipeline?.total_chunks ?? 0} 切片
              </CardTitle>
            </CardHeader>
            <CardContent className='font-num text-[11px] text-muted-foreground'>
              {isInternal
                ? `含 ${docs.filter((d) => d.visibility === 'internal').length} 篇内部机密 + ${docs.filter((d) => d.visibility === 'public').length} 篇公开规范`
                : '公开自助文档（已过滤内部机密）'}
            </CardContent>
          </Card>
        </div>

        <Tabs
          value={activeTab}
          onValueChange={(v) => setActiveTab(v as 'playground' | 'ablation' | 'corpus')}
        >
          <TabsList className='flex-wrap'>
            <TabsTrigger value='playground'>
              <Search className='me-1.5 h-3.5 w-3.5' />
              混合检索与溯源问答实验台
            </TabsTrigger>
            <TabsTrigger value='ablation'>
              <GitCompare className='me-1.5 h-3.5 w-3.5' />
              多引擎检索消融对比 (6 路)
            </TabsTrigger>
            <TabsTrigger value='corpus'>
              <BookOpenText className='me-1.5 h-3.5 w-3.5' />
              知识语料与切片管理 ({docs.length})
            </TabsTrigger>
          </TabsList>

          {/* Tab 1: Hybrid RAG Playground + SSE Grounded QA */}
          <TabsContent value='playground' className='mt-4 space-y-4'>
            <Card>
              <CardHeader className='pb-3'>
                <div className='flex flex-wrap items-center justify-between gap-2'>
                  <div>
                    <CardTitle className='text-sm font-semibold'>
                      两阶段混合 RAG 白盒诊断 & 流式角标溯源问答
                    </CardTitle>
                    <CardDescription className='mt-0.5 text-xs'>
                      支持切换检索策略、查看阶段耗时瀑布、对比 Dense / BM25 排名及 Rerank 跃迁，并联动高亮点选切片
                    </CardDescription>
                  </div>
                  <div className='flex items-center gap-2 rounded-lg border border-border/80 bg-secondary/45 px-3 py-1.5'>
                    <Switch
                      id='rag-qa-switch'
                      checked={qaEnabled}
                      onCheckedChange={setQaEnabled}
                    />
                    <Label htmlFor='rag-qa-switch' className='cursor-pointer text-xs font-medium'>
                      流式生成溯源回答 (SSE)
                    </Label>
                  </div>
                </div>
              </CardHeader>
              <CardContent className='space-y-3.5'>
                {/* Preset Demo Pills */}
                <div className='flex flex-wrap items-center gap-1.5'>
                  <span className='me-1 text-[11px] font-medium text-muted-foreground'>
                    演示提问：
                  </span>
                  {(overview?.preset_queries ?? []).map((p) => (
                    <button
                      key={p.label}
                      type='button'
                      onClick={() => {
                        setQuery(p.query)
                        handleRunPlayground(p.query)
                      }}
                      className='inline-flex items-center gap-1.5 rounded-full border border-border/80 bg-secondary/50 px-2.5 py-1 text-[11px] transition-colors hover:border-[var(--brand-clay)]/50 hover:bg-[var(--brand-clay-soft)]'
                    >
                      <span className='font-medium text-foreground'>{p.label}</span>
                      <span className='text-[10px] text-[var(--brand-clay)]'>{p.tag}</span>
                    </button>
                  ))}
                </div>

                {/* Controls Row: Search Input + CTA on Row 1, Strategy/Category/Top-K on Row 2 */}
                <div className='space-y-2.5'>
                  <div className='flex flex-col gap-2 sm:flex-row'>
                    <Input
                      className='min-w-0 flex-1'
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && !e.shiftKey) {
                          e.preventDefault()
                          handleRunPlayground()
                        }
                      }}
                      placeholder='输入广告联盟业务制度、核减仲裁或技术联调问题...'
                    />
                    <Button
                      className='shrink-0 whitespace-nowrap px-4'
                      disabled={!query.trim() || isRunningSearch}
                      onClick={() => handleRunPlayground()}
                    >
                      {isRunningSearch ? (
                        <Loader2 className='me-1.5 h-3.5 w-3.5 animate-spin' />
                      ) : (
                        <Search className='me-1.5 h-3.5 w-3.5' />
                      )}
                      {qaEnabled ? '检索并生成回答' : '执行检索诊断'}
                    </Button>
                  </div>

                  <div className='flex flex-wrap items-center gap-2'>
                    <Select value={mode} onValueChange={(v) => setMode(v as RetrievalMode)}>
                      <SelectTrigger className='h-8 w-full text-xs sm:w-64'>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {MODE_OPTIONS.map((opt) => (
                          <SelectItem key={opt.value} value={opt.value}>
                            {opt.label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>

                    <Select value={categoryFilter} onValueChange={setCategoryFilter}>
                      <SelectTrigger className='h-8 w-40 text-xs'>
                        <SelectValue placeholder='全部分类' />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value='all'>全部分类</SelectItem>
                        {(overview?.categories ?? []).map((cat) => (
                          <SelectItem key={cat} value={cat}>
                            {cat}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>

                    <Select value={topK} onValueChange={setTopK}>
                      <SelectTrigger className='font-num h-8 w-28 text-xs'>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value='3'>Top 3</SelectItem>
                        <SelectItem value='5'>Top 5</SelectItem>
                        <SelectItem value='8'>Top 8</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                </div>

                {/* Stage Waterfall Bar */}
                {retrievalResult && timings && (
                  <div className='space-y-2 rounded-xl border border-border/80 bg-secondary/35 p-3 text-xs'>
                    <div className='flex flex-wrap items-center justify-between gap-2'>
                      <div className='flex flex-wrap items-center gap-2'>
                        <Badge variant='outline' className='font-num text-[11px]'>
                          向量源: {retrievalResult.embed_source}
                        </Badge>
                        <Badge
                          variant={retrievalResult.rerank_used ? 'default' : 'secondary'}
                          className='text-[11px]'
                        >
                          {retrievalResult.rerank_used
                            ? 'bge-reranker-v2-m3 精排生效'
                            : MODE_OPTIONS.find((m) => m.value === retrievalResult.mode)?.short}
                        </Badge>
                        <span className='font-num text-[11px] text-muted-foreground'>
                          召回 {retrievalResult.recall_count} 条
                          {retrievalResult.dense_recall_count != null &&
                          (retrievalResult.bm25_recall_count != null ||
                            retrievalResult.es_recall_count != null)
                            ? ` (Dense ${retrievalResult.dense_recall_count} / ES ${retrievalResult.es_recall_count ?? 0} / BM25 ${retrievalResult.bm25_recall_count ?? 0})`
                            : ''}{' '}
                          → 输出 Top {retrievalResult.hits.length}
                          {retrievalResult.es_fallback ? ' · 已优雅降级 Milvus' : ''}
                        </span>
                      </div>
                      <span className='font-num font-semibold text-foreground'>
                        总耗时 {(timings.total_ms + genMs).toFixed(0)}ms
                      </span>
                    </div>

                    <div className='flex h-2 w-full overflow-hidden rounded-full bg-background'>
                      <div
                        className='bg-sky-600/80'
                        style={{ width: `${Math.max(2, (timings.embed_ms / waterfallTotal) * 100)}%` }}
                        title={`Embedding: ${timings.embed_ms}ms`}
                      />
                      <div
                        className='bg-[var(--brand-sage)]'
                        style={{ width: `${Math.max(2, (timings.recall_ms / waterfallTotal) * 100)}%` }}
                        title={`Milvus 召回: ${timings.recall_ms}ms`}
                      />
                      <div
                        className='bg-[var(--brand-clay)]'
                        style={{ width: `${(timings.rerank_ms / waterfallTotal) * 100}%` }}
                        title={`Rerank 精排: ${timings.rerank_ms}ms`}
                      />
                      {genMs > 0 && (
                        <div
                          className='bg-amber-500/85'
                          style={{ width: `${(genMs / waterfallTotal) * 100}%` }}
                          title={`LLM 溯源生成: ${genMs}ms`}
                        />
                      )}
                    </div>

                    <div className='font-num flex flex-wrap items-center gap-4 text-[11px] text-muted-foreground'>
                      <span className='flex items-center gap-1.5'>
                        <span className='h-2 w-2 rounded-full bg-sky-600/80' />
                        Embedding {timings.embed_ms}ms
                      </span>
                      <span className='flex items-center gap-1.5'>
                        <span className='h-2 w-2 rounded-full bg-[var(--brand-sage)]' />
                        多引擎召回 {timings.recall_ms}ms
                      </span>
                      <span className='flex items-center gap-1.5'>
                        <span className='h-2 w-2 rounded-full bg-[var(--brand-clay)]' />
                        Rerank 精排 {timings.rerank_ms}ms
                      </span>
                      {genMs > 0 && (
                        <span className='flex items-center gap-1.5'>
                          <span className='h-2 w-2 rounded-full bg-amber-500/85' />
                          LLM 溯源生成 {genMs}ms
                        </span>
                      )}
                    </div>

                    {(retrievalResult.category_buckets ?? []).length > 0 && (
                      <div className='flex flex-wrap items-center gap-1.5 pt-1 text-[11px]'>
                        <span className='text-muted-foreground'>ES Terms 分面聚合:</span>
                        {(retrievalResult.category_buckets ?? []).map((b) => (
                          <button
                            key={b.category}
                            type='button'
                            onClick={() => {
                              setCategoryFilter(b.category)
                              handleRunPlayground()
                            }}
                            className='font-num rounded-md border border-border/80 bg-background px-2 py-0.5 text-[10.5px] text-foreground transition-colors hover:border-[var(--brand-clay)]/60'
                          >
                            {b.category} ({b.count})
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </CardContent>
            </Card>

            {/* Dual Column Results: Streaming Grounded Answer + White-Box Chunks */}
            {retrievalResult ? (
              <div className='grid gap-4 lg:grid-cols-12'>
                {(qaEnabled || qaAnswer) && (
                  <Card className='lg:col-span-5'>
                    <CardHeader className='border-b border-border/60 pb-3'>
                      <div className='flex items-center justify-between gap-2'>
                        <CardTitle className='flex items-center gap-1.5 text-sm font-semibold'>
                          <Sparkles className='h-4 w-4 text-[var(--brand-clay)]' />
                          防幻觉溯源回答
                        </CardTitle>
                        {qaStreaming ? (
                          <Badge variant='outline' className='font-num text-[10.5px]'>
                            <Loader2 className='me-1 h-3 w-3 animate-spin text-[var(--brand-clay)]' />
                            SSE 生成中
                          </Badge>
                        ) : qaMeta ? (
                          <Badge variant='outline' className='font-num text-[10.5px]'>
                            {qaMeta.model_used} · {qaMeta.generation_ms}ms
                          </Badge>
                        ) : null}
                      </div>
                      <CardDescription className='text-[11px]'>
                        点击正文中 <span className='font-num text-[var(--brand-clay)]'>[1]</span>{' '}
                        <span className='font-num text-[var(--brand-clay)]'>[2]</span> 角标，可联动定位右侧原始切片
                      </CardDescription>
                    </CardHeader>
                    <CardContent className='pt-4'>
                      {qaAnswer ? (
                        <GroundedAnswerRenderer
                          content={qaAnswer}
                          hitsCount={retrievalResult.hits.length}
                          onClickCitation={handleCitationClick}
                        />
                      ) : (
                        <div className='flex items-center gap-2 py-8 text-xs text-muted-foreground'>
                          <Loader2 className='h-4 w-4 animate-spin text-[var(--brand-clay)]' />
                          正在依据检索切片流式生成回答...
                        </div>
                      )}
                    </CardContent>
                  </Card>
                )}

                <div
                  className={cn(
                    'space-y-3',
                    qaEnabled || qaAnswer ? 'lg:col-span-7' : 'lg:col-span-12'
                  )}
                >
                  {retrievalResult.hits.length === 0 ? (
                    <Card>
                      <CardContent className='py-12 text-center text-xs text-muted-foreground'>
                        当前筛选条件下未命中相关知识切片，请尝试切换分类或使用其他关键词。
                      </CardContent>
                    </Card>
                  ) : (
                    retrievalResult.hits.map((hit, idx) => {
                      const isHighlighted = highlightedHitIdx === idx
                      return (
                        <div
                          key={`${hit.doc_id}-${hit.chunk_index}-${idx}`}
                          ref={(el) => {
                            hitCardRefs.current[idx] = el
                          }}
                          className={cn(
                            'space-y-2.5 rounded-xl border bg-card p-4 text-xs shadow-2xs transition-all',
                            isHighlighted
                              ? 'border-[var(--brand-clay)] ring-2 ring-[var(--brand-clay)]/25'
                              : 'border-border/80'
                          )}
                        >
                          <div className='flex flex-wrap items-start justify-between gap-2'>
                            <div className='flex min-w-0 flex-1 flex-wrap items-center gap-1.5'>
                              <span className='font-num inline-flex h-5 min-w-6 items-center justify-center rounded-md bg-[var(--brand-clay)] px-1.5 text-[11px] font-semibold text-white'>
                                [{idx + 1}]
                              </span>
                              <span className='truncate font-semibold text-foreground'>
                                {hit.doc_title}
                              </span>
                              <Badge variant='outline' className='text-[10.5px]'>
                                {hit.category}
                              </Badge>
                              <Badge variant='secondary' className='font-num text-[10.5px]'>
                                Chunk #{hit.chunk_index + 1}
                              </Badge>
                            </div>

                            {hit.reranked && hit.rank_delta > 0 ? (
                              <Badge className='font-num border border-[var(--brand-sage)]/30 bg-[var(--brand-sage-soft)] text-[10.5px] text-[var(--brand-sage)] hover:bg-[var(--brand-sage-soft)]'>
                                RRF #{hit.coarse_rank} → 精排 #{hit.final_rank} ↑{hit.rank_delta}
                              </Badge>
                            ) : (
                              <Badge variant='outline' className='font-num text-[10.5px]'>
                                终排 #{hit.final_rank}
                                {hit.coarse_rank !== hit.final_rank
                                  ? ` (粗排 #${hit.coarse_rank})`
                                  : ''}
                              </Badge>
                            )}
                          </div>

                          <div className='font-num flex flex-wrap items-center gap-3 text-[11px] text-muted-foreground'>
                            <span>
                              Dense 向量:{' '}
                              <strong className='text-foreground'>
                                {hit.dense_rank != null
                                  ? `#${hit.dense_rank} (${hit.dense_score})`
                                  : '未入召回窗'}
                              </strong>
                            </span>
                            {hit.es_rank != null ? (
                              <>
                                <span>·</span>
                                <span>
                                  ES 倒排:{' '}
                                  <strong className='text-foreground'>
                                    #{hit.es_rank} ({hit.es_score})
                                  </strong>
                                </span>
                              </>
                            ) : (
                              <>
                                <span>·</span>
                                <span>
                                  Milvus BM25:{' '}
                                  <strong className='text-foreground'>
                                    {hit.bm25_rank != null
                                      ? `#${hit.bm25_rank} (${hit.bm25_score})`
                                      : '未入召回窗'}
                                  </strong>
                                </span>
                              </>
                            )}
                            {hit.rerank_score != null && (
                              <>
                                <span>·</span>
                                <span className='text-[var(--brand-clay)]'>
                                  Rerank 置信度:{' '}
                                  <strong>{(hit.rerank_score * 100).toFixed(1)}%</strong>
                                </span>
                              </>
                            )}
                          </div>

                          <HitConfidenceBar hit={hit} />

                          {hit.highlights && hit.highlights.length > 0 ? (
                            <div className='space-y-1'>
                              <div className='inline-flex items-center gap-1 rounded bg-[var(--brand-sage-soft)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--brand-sage)]'>
                                ES 服务端片段高亮摘要
                              </div>
                              <p className='break-words text-[12px] leading-relaxed text-foreground/90'>
                                {parseMarkSegments(hit.highlights.join(' … ')).map((seg, sIdx) =>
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
                            </div>
                          ) : (
                            <p className='break-words text-[12px] leading-relaxed text-foreground/90'>
                              {splitHighlightedSegments(hit.content, retrievalResult.query).map(
                                (seg, sIdx) =>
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
                          )}
                        </div>
                      )
                    })
                  )}
                </div>
              </div>
            ) : (
              <Card>
                <CardContent className='flex flex-col items-center justify-center gap-3 py-12 text-center'>
                  <BookOpenText className='h-8 w-8 text-[var(--brand-clay)]/70' />
                  <div className='space-y-1'>
                    <div className='text-sm font-semibold'>
                      点击上方演示提问或输入问题，实时查看两阶段混合检索全链路
                    </div>
                    <p className='text-xs text-muted-foreground'>
                      可透视 bge-m3 向量召回、中文 BM25 稀疏匹配、RRF 融合与 bge-reranker-v2-m3 精排跃迁
                    </p>
                  </div>
                  <Button size='sm' onClick={() => handleRunPlayground()}>
                    <Search className='me-1.5 h-3.5 w-3.5' />
                    立即运行默认示例
                  </Button>
                </CardContent>
              </Card>
            )}
          </TabsContent>

          {/* Tab 2: 4-Way Retrieval Ablation Matrix */}
          <TabsContent value='ablation' className='mt-4 space-y-4'>
            <Card>
              <CardHeader className='pb-3'>
                <CardTitle className='text-sm font-semibold'>
                  多引擎检索消融对比矩阵（6 路：Milvus 4 路 + ES 倒排 + ES⊕Milvus 跨引擎精排）
                </CardTitle>
                <CardDescription className='text-xs'>
                  同一问题复用单次 Embedding 并发对照 6 种检索方案的 Top-3 召回排序，直观验证 Elasticsearch 倒排提权与 Milvus 语义向量跨引擎互补的价值
                </CardDescription>
              </CardHeader>
              <CardContent className='space-y-3'>
                <div className='flex flex-wrap gap-1.5'>
                  {(overview?.preset_queries ?? []).slice(0, 4).map((p) => (
                    <button
                      key={p.label}
                      type='button'
                      onClick={() => {
                        setQuery(p.query)
                        compareMutation.mutate(p.query)
                      }}
                      className='inline-flex items-center gap-1 rounded-full border border-border/80 bg-secondary/50 px-2.5 py-1 text-[11px] hover:border-[var(--brand-clay)]/50 hover:bg-[var(--brand-clay-soft)]'
                    >
                      <span>{p.label}</span>
                    </button>
                  ))}
                </div>
                <div className='flex flex-col gap-2 sm:flex-row'>
                  <Input
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder='输入对比测试问题...'
                  />
                  <Button
                    disabled={!query.trim() || compareMutation.isPending}
                    onClick={() => compareMutation.mutate(query)}
                    className='shrink-0'
                  >
                    {compareMutation.isPending ? (
                      <Loader2 className='me-1.5 h-3.5 w-3.5 animate-spin' />
                    ) : (
                      <GitCompare className='me-1.5 h-3.5 w-3.5' />
                    )}
                    执行六路消融对比
                  </Button>
                </div>
              </CardContent>
            </Card>

            {compareResult ? (
              <div className='grid gap-4 md:grid-cols-2 xl:grid-cols-3'>
                {compareResult.strategies.map((st) => {
                  const isBest = st.mode === 'hybrid_rerank'
                  const isCrossEngine = st.mode === 'es_milvus_hybrid_rerank'
                  return (
                    <Card
                      key={st.mode}
                      className={cn(
                        'flex flex-col',
                        (isBest || isCrossEngine) &&
                          'border-[var(--brand-clay)]/60 ring-1 ring-[var(--brand-clay)]/20'
                      )}
                    >
                      <CardHeader className='border-b border-border/60 pb-3'>
                        <div className='flex items-center justify-between gap-2'>
                          <CardTitle className='text-[13px] font-semibold'>{st.label}</CardTitle>
                          {isCrossEngine ? (
                            <Badge className='bg-[var(--brand-sage)] text-[10px] text-white hover:bg-[var(--brand-sage)]'>
                              跨引擎异构
                            </Badge>
                          ) : isBest ? (
                            <Badge className='bg-[var(--brand-clay)] text-[10px] text-white hover:bg-[var(--brand-clay)]'>
                              生产推荐
                            </Badge>
                          ) : null}
                        </div>
                        <CardDescription className='text-[11px]'>{st.subtitle}</CardDescription>
                        <div className='font-num flex items-center justify-between pt-1 text-[11px] text-muted-foreground'>
                          <span>耗时 {st.timings.total_ms}ms</span>
                          <span>召回 {st.recall_count} 条</span>
                        </div>
                      </CardHeader>
                      <CardContent className='flex-1 space-y-2.5 pt-3'>
                        {st.hits.length === 0 ? (
                          <div className='py-6 text-center text-xs text-muted-foreground'>
                            无命中切片
                          </div>
                        ) : (
                          st.hits.map((h, i) => (
                            <div
                              key={i}
                              className='space-y-1.5 rounded-lg border border-border/75 bg-background/80 p-2.5 text-[11.5px]'
                            >
                              <div className='flex items-start justify-between gap-1.5'>
                                <span className='line-clamp-1 font-semibold text-foreground'>
                                  #{i + 1} {h.doc_title}
                                </span>
                                {h.rank_delta > 0 && (
                                  <span className='font-num shrink-0 rounded bg-[var(--brand-sage-soft)] px-1 text-[10px] font-semibold text-[var(--brand-sage)]'>
                                    ↑{h.rank_delta}
                                  </span>
                                )}
                              </div>
                              <div className='font-num flex items-center justify-between text-[10.5px] text-muted-foreground'>
                                <span>Chunk #{h.chunk_index + 1}</span>
                                <span className='text-[var(--brand-clay)]'>
                                  {h.rerank_score != null
                                    ? `Rerank ${(h.rerank_score * 100).toFixed(1)}%`
                                    : st.mode === 'dense_only'
                                      ? `Cosine ${h.dense_score ?? '-'}`
                                      : st.mode === 'es_bm25'
                                        ? `ES ${h.es_score ?? '-'}`
                                        : st.mode === 'bm25_only'
                                          ? `BM25 ${h.bm25_score ?? '-'}`
                                          : `RRF ${h.rrf_score}`}
                                </span>
                              </div>
                              <p className='line-clamp-3 break-words text-[11px] leading-relaxed text-muted-foreground'>
                                {h.content}
                              </p>
                            </div>
                          ))
                        )}
                      </CardContent>
                    </Card>
                  )
                })}
              </div>
            ) : (
              <Card>
                <CardContent className='flex flex-col items-center justify-center gap-3 py-12 text-center'>
                  <GitCompare className='h-8 w-8 text-[var(--brand-clay)]/70' />
                  <p className='text-xs text-muted-foreground'>
                    点击「执行四路消融对比」，同屏比对 Dense 向量、中文 BM25、RRF 粗排与 BGE Rerank 精排效果差异
                  </p>
                  <Button size='sm' onClick={() => compareMutation.mutate(query)}>
                    立即运行六路对比
                  </Button>
                </CardContent>
              </Card>
            )}
          </TabsContent>

          {/* Tab 3: Corpus & Chunk Management */}
          <TabsContent value='corpus' className='mt-4 space-y-4'>
            <Card>
              <CardContent className='flex flex-wrap items-center justify-between gap-3 pt-5'>
                <div className='flex min-w-60 flex-1 items-center gap-2'>
                  <Input
                    placeholder='按标题、分类或正文关键词筛选文档...'
                    value={corpusSearch}
                    onChange={(e) => setCorpusSearch(e.target.value)}
                    className='max-w-sm text-xs'
                  />
                  <Select value={corpusCategory} onValueChange={setCorpusCategory}>
                    <SelectTrigger className='w-40 text-xs'>
                      <SelectValue placeholder='全部分类' />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value='all'>全部分类</SelectItem>
                      {(overview?.categories ?? []).map((cat) => (
                        <SelectItem key={cat} value={cat}>
                          {cat}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  {isInternal && (
                    <Select
                      value={corpusVisibility}
                      onValueChange={(v) =>
                        setCorpusVisibility(v as 'all' | 'internal' | 'public')
                      }
                    >
                      <SelectTrigger className='w-32 text-xs'>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value='all'>全部权限</SelectItem>
                        <SelectItem value='internal'>内部机密</SelectItem>
                        <SelectItem value='public'>对外公开</SelectItem>
                      </SelectContent>
                    </Select>
                  )}
                </div>

                {isInternal && (
                  <div className='flex items-center gap-2'>
                    <Button
                      size='sm'
                      variant='outline'
                      onClick={() => {
                        setEditingDoc(null)
                        setEditorUploadMode(true)
                        setEditorOpen(true)
                      }}
                    >
                      <FileUp className='me-1.5 h-3.5 w-3.5' />
                      导入 .md/.txt
                    </Button>
                    <Button
                      size='sm'
                      onClick={() => {
                        setEditingDoc(null)
                        setEditorUploadMode(false)
                        setEditorOpen(true)
                      }}
                    >
                      <Plus className='me-1.5 h-3.5 w-3.5' />
                      新建知识文档
                    </Button>
                  </div>
                )}
              </CardContent>
            </Card>

            {overviewLoading ? (
              <div className='flex h-40 items-center justify-center gap-2 text-xs text-muted-foreground'>
                <Loader2 className='h-4 w-4 animate-spin text-[var(--brand-clay)]' />
                加载知识文档库...
              </div>
            ) : filteredDocs.length === 0 ? (
              <Card>
                <CardContent className='py-10 text-center text-xs text-muted-foreground'>
                  当前筛选条件下暂无知识文档
                </CardContent>
              </Card>
            ) : (
              <div className='grid gap-4 md:grid-cols-2'>
                {filteredDocs.map((doc) => (
                  <Card key={doc.id} className='flex flex-col justify-between'>
                    <CardHeader className='pb-2.5'>
                      <div className='flex items-start justify-between gap-2'>
                        <div className='flex min-w-0 items-start gap-2'>
                          <FileText className='mt-0.5 h-4 w-4 shrink-0 text-[var(--brand-clay)]' />
                          <CardTitle className='line-clamp-2 text-[13.5px] font-semibold leading-snug'>
                            {doc.title}
                          </CardTitle>
                        </div>
                        <Badge
                          variant='outline'
                          className={cn(
                            'shrink-0 text-[10.5px]',
                            doc.visibility === 'public'
                              ? 'border-[var(--brand-sage)]/30 bg-[var(--brand-sage-soft)] text-[var(--brand-sage)]'
                              : 'border-[var(--brand-clay)]/30 bg-[var(--brand-clay-soft)] text-[var(--brand-clay)]'
                          )}
                        >
                          {doc.visibility === 'public' ? (
                            <>
                              <ShieldCheck className='me-1 h-3 w-3' />
                              对外公开
                            </>
                          ) : (
                            <>
                              <Lock className='me-1 h-3 w-3' />
                              内部机密
                            </>
                          )}
                        </Badge>
                      </div>
                      <div className='font-num flex flex-wrap items-center gap-2 pt-1 text-[11px] text-muted-foreground'>
                        <Badge variant='secondary' className='text-[10.5px]'>
                          {doc.category}
                        </Badge>
                        <span>{doc.chunk_count} 个切片</span>
                        <span>·</span>
                        <span>{doc.char_count.toLocaleString()} 字</span>
                        <span>·</span>
                        <span>
                          切分 {doc.chunk_size}/{doc.chunk_overlap}
                        </span>
                        <span className='ms-auto flex items-center gap-1 text-[var(--brand-sage)]'>
                          <CheckCircle2 className='h-3 w-3' />
                          {doc.milvus_synced ? 'Milvus 已同步' : '待同步'}
                        </span>
                      </div>
                    </CardHeader>
                    <CardContent className='space-y-3 pt-0'>
                      <p className='line-clamp-3 break-words rounded-lg bg-secondary/40 p-2.5 text-[11.5px] leading-relaxed text-muted-foreground'>
                        {doc.content}
                      </p>
                      <div className='flex flex-wrap items-center justify-between gap-2 pt-1'>
                        <Button
                          size='sm'
                          variant='outline'
                          onClick={() => setInspectDocId(doc.id)}
                        >
                          <Layers className='me-1.5 h-3.5 w-3.5 text-[var(--brand-clay)]' />
                          透视切片 ({doc.chunk_count})
                          <ArrowUpRight className='ms-1 h-3 w-3 opacity-60' />
                        </Button>

                        {isInternal && (
                          <div className='flex items-center gap-1.5'>
                            <Button
                              size='sm'
                              variant='ghost'
                              onClick={() => {
                                setEditingDoc(doc)
                                setEditorUploadMode(false)
                                setEditorOpen(true)
                              }}
                            >
                              <Pencil className='me-1 h-3.5 w-3.5' />
                              编辑
                            </Button>
                            <Button
                              size='sm'
                              variant='ghost'
                              disabled={resyncDocMutation.isPending}
                              onClick={() => resyncDocMutation.mutate(doc.id)}
                            >
                              <RefreshCw className='me-1 h-3.5 w-3.5' />
                              重切
                            </Button>
                            <Button
                              size='sm'
                              variant='ghost'
                              className='text-destructive hover:bg-destructive/10 hover:text-destructive'
                              onClick={() => setDeleteTarget(doc)}
                            >
                              <Trash2 className='me-1 h-3.5 w-3.5' />
                              删除
                            </Button>
                          </div>
                        )}
                      </div>
                    </CardContent>
                  </Card>
                ))}
              </div>
            )}
          </TabsContent>
        </Tabs>
      </Main>

      <ChunkInspectorDrawer
        docId={inspectDocId}
        onClose={() => setInspectDocId(null)}
        onTestDocInPlayground={(sampleQuery) => {
          setQuery(sampleQuery)
          setActiveTab('playground')
          handleRunPlayground(sampleQuery)
        }}
      />

      <DocEditorDialog
        open={editorOpen}
        editingDoc={editingDoc}
        initialUploadMode={editorUploadMode}
        onOpenChange={setEditorOpen}
        onSaved={() => {
          void queryClient.invalidateQueries({ queryKey: ['knowledge-overview'] })
        }}
      />

      <AlertDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(open) => !open && setDeleteTarget(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>确认删除知识文档？</AlertDialogTitle>
            <AlertDialogDescription>
              将同步从 PostgreSQL 与 Milvus 向量集合中移除《{deleteTarget?.title}》的全部{' '}
              {deleteTarget?.chunk_count ?? 0} 个向量切片，删除后 Agent 将不再检索到该文档。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction
              className='bg-destructive text-white hover:bg-destructive/90'
              onClick={() => deleteTarget && deleteDocMutation.mutate(deleteTarget.id)}
            >
              确认删除
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
