import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Activity,
  AlertTriangle,
  Bot,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronsLeft,
  ChevronsRight,
  Clock,
  Cpu,
  Database,
  ExternalLink,
  FlaskConical,
  GitBranch,
  Layers,
  Radio,
  RefreshCw,
  Search,
  Users,
  Wallet,
  Wrench,
} from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useAuthStore } from '@/stores/auth-store'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { AdNexusHeader } from '@/components/layout/adnexus-header'
import { Main } from '@/components/layout/main'
import { GoldenEvalPanel } from './golden-eval-panel'
import { TraceWaterfallDrawer } from './trace-waterfall-drawer'
import {
  getStatusMeta,
  type AgentMetricItem,
  type ObservabilityOverview,
  type TraceItem,
} from './trace-types'

interface FaultDrillResponse {
  scenario: string
  trace_id: string
  langfuse_trace_id?: string | null
  langfuse_url?: string | null
}

function formatShortTime(iso?: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

const EMPTY_AGENT_METRIC: AgentMetricItem = {
  spans: 0,
  avg_ms: 0,
  errors: 0,
  tokens: 0,
}

export function OrchestratorPage() {
  const queryClient = useQueryClient()
  const token = useAuthStore((s) => s.auth.accessToken)
  const userRole = useAuthStore((s) => s.auth.user?.role)

  const [sseConnected, setSseConnected] = useState(false)
  const [livePulseCount, setLivePulseCount] = useState(0)
  const [latestPulseLabel, setLatestPulseLabel] = useState<string | null>(null)
  const [statusFilter, setStatusFilter] = useState<string>('all')
  const [searchQuery, setSearchQuery] = useState('')
  const [pageSize, setPageSize] = useState<number>(10)
  const [currentPage, setCurrentPage] = useState<number>(1)
  const [activeSection, setActiveSection] = useState<string>('tracing')
  const [selectedTraceId, setSelectedTraceId] = useState<string | null>(null)

  const { data, isLoading } = useQuery({
    queryKey: ['orchestrator-overview'],
    queryFn: async () =>
      (await api.get<ObservabilityOverview>('/orchestrator/overview')).data,
  })

  useEffect(() => {
    if (!token) return
    const es = new EventSource(
      `/api/v1/orchestrator/stream?token=${encodeURIComponent(token)}`,
    )
    es.onopen = () => setSseConnected(true)
    es.onmessage = (ev) => {
      try {
        const parsed = JSON.parse(ev.data)
        if (parsed.type === 'connected') {
          setSseConnected(true)
          return
        }
        if (parsed.id) {
          setLivePulseCount((c) => c + 1)
          if (parsed.source_agent && parsed.target_agent) {
            setLatestPulseLabel(
              `${parsed.source_agent} → ${parsed.target_agent} (${parsed.step_name || parsed.event_type})`,
            )
          }
          queryClient.invalidateQueries({ queryKey: ['orchestrator-overview'] })
        }
      } catch {
        // ignore heartbeat
      }
    }
    es.onerror = () => setSseConnected(false)
    return () => es.close()
  }, [token, queryClient])

  const faultDrillMutation = useMutation({
    mutationFn: async (
      scenario: 'tool_exception' | 'primary_llm_failover',
    ) => {
      const res = await api.post<FaultDrillResponse>(
        '/orchestrator/fault-drill',
        { scenario },
      )
      return res.data
    },
    onSuccess: async (res) => {
      await queryClient.invalidateQueries({
        queryKey: ['orchestrator-overview'],
      })
      await queryClient.refetchQueries({
        queryKey: ['orchestrator-overview'],
      })
      setStatusFilter('all')
      setCurrentPage(1)
      setSelectedTraceId(res.trace_id)
      toast.success(
        res.scenario === 'tool_exception'
          ? '已生成「Tool 参数异常中断」故障链路并写入 Langfuse'
          : '已生成「主模型超时 Failover」容灾链路并写入 Langfuse',
      )
    },
    onError: () => {
      toast.error('故障演练触发失败，请确认当前账号拥有内部管理权限')
    },
  })

  const isInternal =
    data?.is_internal ?? (userRole ? userRole !== 'advertiser' : false)
  const kpis = data?.kpis
  const langfuse = data?.langfuse
  const providerBalance = data?.provider_balance
  const agentMetrics = data?.agent_metrics ?? {}
  const toolMetrics = data?.tool_metrics ?? []
  const traces = data?.traces ?? []

  const orchStats = agentMetrics.orchestrator ?? EMPTY_AGENT_METRIC
  const salesStats = agentMetrics.sales ?? EMPTY_AGENT_METRIC
  const toolStats = agentMetrics.tools ?? EMPTY_AGENT_METRIC
  const monitorStats = agentMetrics.monitor ?? EMPTY_AGENT_METRIC
  const crmStats = agentMetrics.crm ?? EMPTY_AGENT_METRIC

  const latestTrace = traces[0]
  const latestSpan =
    latestTrace?.spans[latestTrace.spans.length - 1] ?? undefined
  const isEdgeActive = (a: string, b: string) =>
    Boolean(
      latestSpan &&
        ((latestSpan.source_agent.includes(a) &&
          latestSpan.target_agent.includes(b)) ||
          (latestSpan.source_agent.includes(b) &&
            latestSpan.target_agent.includes(a))),
    )

  const filteredTraces = traces.filter((trace) => {
    if (statusFilter !== 'all' && trace.overall_status !== statusFilter) {
      return false
    }
    const q = searchQuery.trim().toLowerCase()
    if (!q) return true
    return (
      trace.trace_id.toLowerCase().includes(q) ||
      trace.workflow_label.toLowerCase().includes(q) ||
      trace.entry_summary.toLowerCase().includes(q) ||
      (trace.failed_step ?? '').toLowerCase().includes(q) ||
      trace.models.some((m) => m.toLowerCase().includes(q))
    )
  })

  const totalFiltered = filteredTraces.length
  const totalPages = Math.max(1, Math.ceil(totalFiltered / pageSize))
  const safePage = Math.min(currentPage, totalPages)
  const pageStart = (safePage - 1) * pageSize
  const pagedTraces = filteredTraces.slice(pageStart, pageStart + pageSize)

  const selectedTrace: TraceItem | null =
    traces.find((t) => t.trace_id === selectedTraceId) ?? null

  return (
    <>
      <AdNexusHeader
        title='多 Agent 调度与可观测中心'
        subtitle='LangGraph 全链路瀑布流追踪 · Tool 入参与异常定位 · 官方通道状态与 Langfuse 审计'
        actions={
          <div className='flex flex-wrap items-center gap-2'>
            <span className='inline-flex items-center gap-1.5 rounded-full border border-border/80 bg-card px-2.5 py-1 text-[11px] font-medium'>
              <Radio
                className={`h-3 w-3 ${
                  sseConnected
                    ? 'animate-pulse text-[var(--brand-sage)]'
                    : 'text-muted-foreground'
                }`}
              />
              <span>{sseConnected ? 'SSE 实时流在线' : '连接重连中'}</span>
              {livePulseCount > 0 ? (
                <span className='font-num rounded bg-[var(--brand-sage)]/10 px-1 text-[10px] text-[var(--brand-sage)]'>
                  +{livePulseCount}
                </span>
              ) : null}
            </span>

            {isInternal ? (
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    size='sm'
                    variant='outline'
                    disabled={faultDrillMutation.isPending}
                    className='h-7 gap-1.5 border-[#C96442]/40 bg-white px-2.5 text-xs text-stone-800 hover:bg-[#FAF9F5]'
                  >
                    <FlaskConical className='h-3.5 w-3.5 text-[#C96442]' />
                    {faultDrillMutation.isPending ? '演练注入中...' : '故障演练'}
                    <ChevronDown className='h-3 w-3 text-stone-400' />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align='end' className='w-64'>
                  <DropdownMenuLabel className='text-[11px] text-stone-500'>
                    注入真实异常 Span（同步上报 Langfuse）
                  </DropdownMenuLabel>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    onSelect={() =>
                      faultDrillMutation.mutate('tool_exception')
                    }
                    className='cursor-pointer gap-2 text-xs'
                  >
                    <AlertTriangle className='h-3.5 w-3.5 text-rose-600' />
                    <div className='flex flex-col'>
                      <span className='font-medium'>
                        模拟 Tool 参数异常中断
                      </span>
                      <span className='text-[11px] text-muted-foreground'>
                        负预算触发 calculate_campaign_quote 报错
                      </span>
                    </div>
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    onSelect={() =>
                      faultDrillMutation.mutate('primary_llm_failover')
                    }
                    className='cursor-pointer gap-2 text-xs'
                  >
                    <RefreshCw className='h-3.5 w-3.5 text-amber-600' />
                    <div className='flex flex-col'>
                      <span className='font-medium'>
                        模拟主模型超时 Failover
                      </span>
                      <span className='text-[11px] text-muted-foreground'>
                        DeepSeek 超时自动切换 Qwen-Plus 兜底
                      </span>
                    </div>
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            ) : null}

            {isInternal && langfuse?.public_url ? (
              <Button
                asChild
                size='sm'
                variant='outline'
                className='h-7 gap-1.5 bg-white px-2.5 text-xs font-medium'
              >
                <a
                  href={langfuse.public_url}
                  target='_blank'
                  rel='noreferrer noopener'
                >
                  <span
                    className={`h-2 w-2 rounded-full ${
                      langfuse.online ? 'bg-[#167A4B]' : 'bg-amber-500'
                    }`}
                  />
                  {langfuse.version
                    ? `Langfuse v${langfuse.version.split('.')[0]} 控制台`
                    : 'Langfuse 控制台'}
                  <ExternalLink className='h-3 w-3 text-stone-500' />
                </a>
              </Button>
            ) : null}
          </div>
        }
      />

      <Main className='space-y-5'>
        <Tabs
          value={isInternal ? activeSection : 'tracing'}
          onValueChange={setActiveSection}
          className='space-y-4'
        >
          {isInternal ? (
            <TabsList>
              <TabsTrigger value='tracing' className='gap-1.5 text-xs'>
                <Activity className='h-3.5 w-3.5' />
                链路追踪与拓扑
              </TabsTrigger>
              <TabsTrigger value='evals' className='gap-1.5 text-xs'>
                <FlaskConical className='h-3.5 w-3.5' />
                Golden 基准评测 (12 Cases)
              </TabsTrigger>
            </TabsList>
          ) : null}

          <TabsContent value='tracing' className='mt-0 space-y-5'>
        {/* Row 1: 4 APM & FinOps KPI Cards */}
        <div className='grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4'>
          <Card className='border-stone-200/80 bg-card py-4'>
            <CardContent className='flex items-start justify-between px-5'>
              <div className='space-y-1'>
                <p className='text-xs font-medium text-muted-foreground'>
                  全链路成功率 (Traces)
                </p>
                <p className='font-num text-2xl font-semibold tracking-tight text-stone-900'>
                  {kpis ? `${kpis.success_rate_pct.toFixed(1)}%` : '—'}
                </p>
                <p className='font-num text-[11px] text-muted-foreground'>
                  共 {kpis?.total_traces ?? 0} 条链路 · 异常{' '}
                  <span className='font-medium text-rose-600'>
                    {kpis?.error_traces ?? 0}
                  </span>{' '}
                  · 容灾 {kpis?.failover_traces ?? 0}
                </p>
              </div>
              <span className='flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-50 text-[#167A4B]'>
                <Activity className='h-4 w-4' />
              </span>
            </CardContent>
          </Card>

          <Card className='border-stone-200/80 bg-card py-4'>
            <CardContent className='flex items-start justify-between px-5'>
              <div className='space-y-1'>
                <p className='text-xs font-medium text-muted-foreground'>
                  P50 / P95 端到端耗时
                </p>
                <p className='font-num text-2xl font-semibold tracking-tight text-stone-900'>
                  {kpis ? `${kpis.p50_latency_ms} / ${kpis.p95_latency_ms}` : '—'}{' '}
                  <span className='text-xs font-normal text-muted-foreground'>
                    ms
                  </span>
                </p>
                <p className='font-num text-[11px] text-muted-foreground'>
                  平均 {kpis?.avg_latency_ms ?? 0} ms · 累计{' '}
                  {kpis?.total_spans ?? 0} spans
                </p>
              </div>
              <span className='flex h-9 w-9 items-center justify-center rounded-xl bg-stone-100 text-stone-700'>
                <Clock className='h-4 w-4' />
              </span>
            </CardContent>
          </Card>

          <Card className='border-stone-200/80 bg-card py-4'>
            <CardContent className='flex items-start justify-between px-5'>
              <div className='space-y-1'>
                <p className='text-xs font-medium text-muted-foreground'>
                  真实 Token 消耗
                </p>
                <p className='font-num text-2xl font-semibold tracking-tight text-stone-900'>
                  {kpis ? kpis.total_tokens.toLocaleString() : '—'}
                </p>
                <p className='font-num text-[11px] leading-snug text-muted-foreground'>
                  未命中{' '}
                  {(
                    kpis?.total_cache_miss_tokens ??
                    Math.max(
                      0,
                      (kpis?.total_prompt_tokens ?? 0) -
                        (kpis?.total_cached_tokens ?? 0),
                    )
                  ).toLocaleString()}{' '}
                  · 缓存 {(kpis?.total_cached_tokens ?? 0).toLocaleString()} · 输出{' '}
                  {(kpis?.total_completion_tokens ?? 0).toLocaleString()} · 今日{' '}
                  {(kpis?.today_tokens ?? 0).toLocaleString()}
                </p>
              </div>
              <span className='flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-orange-50 text-[#C96442]'>
                <Cpu className='h-4 w-4' />
              </span>
            </CardContent>
          </Card>

          <Card className='border-stone-200/80 bg-card py-4'>
            <CardContent className='flex items-start justify-between px-5'>
              {isInternal && providerBalance?.supported ? (
                <>
                  <div className='min-w-0 space-y-1'>
                    <div className='flex items-center gap-1.5'>
                      <p className='text-xs font-medium text-muted-foreground'>
                        官方通道实时余额
                      </p>
                      {providerBalance.is_available === false ? (
                        <Badge
                          variant='outline'
                          className='border-rose-200 bg-rose-50 px-1.5 py-0 text-[10px] text-rose-700'
                        >
                          余额不足
                        </Badge>
                      ) : null}
                    </div>
                    <p className='font-num text-2xl font-semibold tracking-tight text-stone-900'>
                      {providerBalance.currency_symbol || '¥'}
                      {providerBalance.total_balance}
                    </p>
                    <p className='font-num text-[11px] leading-snug text-muted-foreground'>
                      {providerBalance.provider}（充值{' '}
                      {providerBalance.currency_symbol || '¥'}
                      {providerBalance.topped_up_balance}） · Langfuse{' '}
                      {langfuse?.online ? (
                        <span className='font-medium text-[#167A4B]'>
                          v{langfuse.version || '4'} 在线
                        </span>
                      ) : (
                        <span className='text-amber-700'>本地审计</span>
                      )}
                    </p>
                  </div>
                  <span className='flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-amber-50 text-amber-700'>
                    <Wallet className='h-4 w-4' />
                  </span>
                </>
              ) : isInternal ? (
                <>
                  <div className='space-y-1'>
                    <p className='text-xs font-medium text-muted-foreground'>
                      观测引擎与通道状态
                    </p>
                    <p className='font-num text-2xl font-semibold tracking-tight text-stone-900'>
                      {langfuse?.online
                        ? `v${langfuse.version || '4'}`
                        : '本地模式'}
                    </p>
                    <p className='text-[11px] text-muted-foreground'>
                      当前通道未开放官方余额接口 · 仅统计精确 Token
                    </p>
                  </div>
                  <span className='flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-amber-50 text-amber-700'>
                    <Wallet className='h-4 w-4' />
                  </span>
                </>
              ) : (
                <>
                  <div className='space-y-1'>
                    <p className='text-xs font-medium text-muted-foreground'>
                      多租户链路隔离
                    </p>
                    <p className='font-num text-2xl font-semibold tracking-tight text-stone-900'>
                      RLS 已启用
                    </p>
                    <p className='text-[11px] text-muted-foreground'>
                      仅展示当前租户专属会话与工具调用流水
                    </p>
                  </div>
                  <span className='flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-50 text-[#167A4B]'>
                    <Wallet className='h-4 w-4' />
                  </span>
                </>
              )}
            </CardContent>
          </Card>
        </div>

        {/* Row 2: Topology (8 cols) + Tool/Model Breakdown (4 cols) */}
        <div className='grid grid-cols-1 gap-4 lg:grid-cols-12'>
          <Card className='overflow-hidden p-0 lg:col-span-8'>
            <div className='flex flex-wrap items-center justify-between gap-2 border-b px-5 py-3'>
              <div className='flex items-center gap-2'>
                <GitBranch className='h-4 w-4 text-[#C96442]' />
                <span className='text-sm font-semibold'>
                  多智能体实时协作拓扑
                </span>
                {(latestPulseLabel || latestSpan) && (
                  <Badge variant='outline' className='font-num text-[10px]'>
                    最近脉冲：
                    {latestPulseLabel ||
                      `${latestSpan?.source_agent} → ${latestSpan?.target_agent} (${latestSpan?.step_name})`}
                  </Badge>
                )}
              </div>
              <span className='font-num text-[11px] text-muted-foreground'>
                累计事件 {kpis?.total_spans ?? 0} spans
              </span>
            </div>

            <div className='bg-dot-grid relative h-72 w-full overflow-x-auto bg-background/60'>
              <div className='relative h-full min-w-[580px]'>
                <svg
                  className='pointer-events-none absolute inset-0 h-full w-full'
                  viewBox='0 0 900 280'
                  preserveAspectRatio='none'
                >
                  <path
                    d='M 250 140 C 282 140, 285 68, 315 68'
                    fill='none'
                    stroke={
                      isEdgeActive('调度', '商务')
                        ? '#c96442'
                        : 'var(--border)'
                    }
                    strokeWidth={isEdgeActive('调度', '商务') ? '2.5' : '1.75'}
                    strokeDasharray='6 6'
                    className='animate-flow-dash'
                  />
                  <path
                    d='M 556 68 C 590 68, 600 68, 630 68'
                    fill='none'
                    stroke={
                      isEdgeActive('商务', '工具')
                        ? '#c96442'
                        : 'var(--border)'
                    }
                    strokeWidth={isEdgeActive('商务', '工具') ? '2.5' : '1.75'}
                    strokeDasharray='6 6'
                    className='animate-flow-dash'
                  />
                  <path
                    d='M 250 140 C 282 140, 285 212, 315 212'
                    fill='none'
                    stroke={
                      isEdgeActive('调度', '监控')
                        ? '#c96442'
                        : 'var(--border)'
                    }
                    strokeWidth={isEdgeActive('调度', '监控') ? '2.5' : '1.75'}
                    strokeDasharray='6 6'
                    className='animate-flow-dash'
                  />
                  <path
                    d='M 250 140 C 420 140, 500 212, 630 212'
                    fill='none'
                    stroke={
                      isEdgeActive('调度', '客户')
                        ? '#c96442'
                        : 'var(--border)'
                    }
                    strokeWidth={isEdgeActive('调度', '客户') ? '2.5' : '1.75'}
                    strokeDasharray='6 6'
                    className='animate-flow-dash'
                  />
                  <path
                    d='M 556 212 C 590 212, 600 212, 630 212'
                    fill='none'
                    stroke={
                      isEdgeActive('监控', '客户')
                        ? '#c96442'
                        : 'var(--border)'
                    }
                    strokeWidth={isEdgeActive('监控', '客户') ? '2.5' : '1.75'}
                    strokeDasharray='6 6'
                    className='animate-flow-dash'
                  />
                </svg>

                {/* Node 1: 调度中枢 */}
                <div className='absolute top-1/2 left-[2%] w-[26%] -translate-y-1/2 rounded-xl border border-[var(--brand-clay)]/50 bg-card p-3 shadow-sm'>
                  <div className='flex items-center justify-between gap-1.5'>
                    <div className='flex min-w-0 items-center gap-2'>
                      <span className='flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-[var(--brand-clay-soft)] text-[var(--brand-clay)]'>
                        <Cpu className='h-4 w-4' />
                      </span>
                      <span className='truncate text-xs font-semibold'>调度中枢</span>
                    </div>
                    <span
                      className={`h-2 w-2 shrink-0 rounded-full ${
                        orchStats.errors > 0
                          ? 'bg-rose-600'
                          : 'bg-[var(--brand-sage)]'
                      }`}
                    />
                  </div>
                  <p className='mt-1.5 truncate text-[11px] text-muted-foreground'>
                    意图分发 · HITL · Failover
                  </p>
                  <div className='mt-2 flex items-center justify-between border-t border-border/60 pt-1.5 font-num text-[10px] text-muted-foreground'>
                    <span>{orchStats.spans} spans</span>
                    <span>{orchStats.avg_ms}ms</span>
                    <span>{orchStats.tokens}t</span>
                  </div>
                </div>

                {/* Node 2: 商务对话 Agent */}
                <div className='absolute top-[11%] left-[35%] w-[27%] rounded-xl border bg-card p-3 shadow-sm'>
                  <div className='flex items-center justify-between gap-1.5'>
                    <div className='flex min-w-0 items-center gap-2'>
                      <span className='flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-secondary text-foreground'>
                        <Bot className='h-4 w-4' />
                      </span>
                      <span className='truncate text-xs font-semibold'>
                        商务对话 Agent
                      </span>
                    </div>
                    <span
                      className={`h-2 w-2 shrink-0 rounded-full ${
                        salesStats.errors > 0
                          ? 'bg-rose-600'
                          : 'bg-[var(--brand-sage)]'
                      }`}
                    />
                  </div>
                  <p className='mt-1.5 truncate text-[11px] text-muted-foreground'>
                    谈单算价 · RAG 检索问答
                  </p>
                  <div className='mt-1.5 flex items-center justify-between border-t border-border/60 pt-1.5 font-num text-[10px] text-muted-foreground'>
                    <span>{salesStats.spans} spans</span>
                    <span>{salesStats.avg_ms}ms</span>
                    <span>{salesStats.tokens}t</span>
                  </div>
                </div>

                {/* Node 3: Milvus & PG 工具引擎 */}
                <div className='absolute top-[11%] left-[70%] w-[28%] rounded-xl border bg-card p-3 shadow-sm'>
                  <div className='flex items-center justify-between gap-1.5'>
                    <div className='flex min-w-0 items-center gap-2'>
                      <span className='flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-secondary text-foreground'>
                        <Database className='h-4 w-4' />
                      </span>
                      <span className='truncate text-xs font-semibold'>
                        Milvus & PG 工具引擎
                      </span>
                    </div>
                    <span
                      className={`h-2 w-2 shrink-0 rounded-full ${
                        toolStats.errors > 0
                          ? 'bg-rose-600'
                          : 'bg-[var(--brand-sage)]'
                      }`}
                    />
                  </div>
                  <p className='mt-1.5 truncate text-[11px] text-muted-foreground'>
                    向量检索引擎 · Tool 参数校验
                  </p>
                  <div className='mt-1.5 flex items-center justify-between border-t border-border/60 pt-1.5 font-num text-[10px] text-muted-foreground'>
                    <span>{toolStats.spans} spans</span>
                    <span>{toolStats.avg_ms}ms</span>
                    {toolStats.errors > 0 ? (
                      <span className='font-semibold text-rose-600'>
                        {toolStats.errors} err
                      </span>
                    ) : (
                      <span>0 err</span>
                    )}
                  </div>
                </div>

                {/* Node 4: 数据监控 Agent */}
                <div className='absolute bottom-[11%] left-[35%] w-[27%] rounded-xl border bg-card p-3 shadow-sm'>
                  <div className='flex items-center justify-between gap-1.5'>
                    <div className='flex min-w-0 items-center gap-2'>
                      <span className='flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-secondary text-foreground'>
                        <Activity className='h-4 w-4' />
                      </span>
                      <span className='truncate text-xs font-semibold'>
                        数据监控 Agent
                      </span>
                    </div>
                    <span
                      className={`h-2 w-2 shrink-0 rounded-full ${
                        monitorStats.errors > 0
                          ? 'bg-rose-600'
                          : 'bg-[var(--brand-sage)]'
                      }`}
                    />
                  </div>
                  <p className='mt-1.5 truncate text-[11px] text-muted-foreground'>
                    空耗/CVR 异动巡检 · 归因诊断
                  </p>
                  <div className='mt-1.5 flex items-center justify-between border-t border-border/60 pt-1.5 font-num text-[10px] text-muted-foreground'>
                    <span>{monitorStats.spans} spans</span>
                    <span>{monitorStats.avg_ms}ms</span>
                    <span>{monitorStats.tokens}t</span>
                  </div>
                </div>

                {/* Node 5: 客户管理 Agent */}
                <div className='absolute bottom-[11%] left-[70%] w-[28%] rounded-xl border bg-card p-3 shadow-sm'>
                  <div className='flex items-center justify-between gap-1.5'>
                    <div className='flex min-w-0 items-center gap-2'>
                      <span className='flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-secondary text-foreground'>
                        <Users className='h-4 w-4' />
                      </span>
                      <span className='truncate text-xs font-semibold'>
                        客户管理 Agent
                      </span>
                    </div>
                    <span
                      className={`h-2 w-2 rounded-full ${
                        crmStats.errors > 0
                          ? 'bg-rose-600'
                          : 'bg-[var(--brand-sage)]'
                      }`}
                    />
                  </div>
                  <p className='mt-1.5 text-[11px] text-muted-foreground'>
                    特批流转 · 线索落库与 SOP 派发
                  </p>
                  <div className='mt-1.5 flex items-center justify-between border-t border-border/60 pt-1.5 font-num text-[10px] text-muted-foreground'>
                    <span>{crmStats.spans} spans</span>
                    <span>{crmStats.avg_ms}ms</span>
                    <span>{crmStats.tokens}t</span>
                  </div>
                </div>
              </div>
            </div>
          </Card>

          {/* Right 4 cols: Tool / Step Breakdown */}
          <Card className='flex flex-col border-stone-200/80 py-0 lg:col-span-4'>
            <CardHeader className='flex flex-row items-center justify-between border-b px-4 py-3'>
              <CardTitle className='flex items-center gap-1.5 text-sm font-semibold'>
                <Wrench className='h-4 w-4 text-[#C96442]' />
                高频步骤 & Tool 性能榜
              </CardTitle>
              <span className='font-num text-[11px] text-muted-foreground'>
                Top {toolMetrics.length}
              </span>
            </CardHeader>
            <CardContent className='flex-1 divide-y divide-stone-100 overflow-y-auto px-4 py-1'>
              {toolMetrics.length === 0 ? (
                <div className='py-10 text-center text-xs text-muted-foreground'>
                  暂无 Tool/Step 调用指标
                </div>
              ) : (
                toolMetrics.map((tool) => (
                  <div
                    key={tool.name}
                    className='flex items-center justify-between gap-2 py-2.5 text-xs'
                  >
                    <div className='min-w-0'>
                      <div className='truncate font-mono text-[11px] font-medium text-stone-800'>
                        {tool.name}
                      </div>
                      <div className='mt-0.5 font-num text-[11px] text-muted-foreground'>
                        {tool.calls} 次调用 · 均值 {tool.avg_ms} ms
                      </div>
                    </div>
                    <div className='flex shrink-0 items-center gap-1.5'>
                      {tool.errors > 0 ? (
                        <Badge
                          variant='outline'
                          className='border-rose-200 bg-rose-50 font-num text-[10px] text-rose-700'
                        >
                          {tool.errors} 报错
                        </Badge>
                      ) : null}
                      {tool.tokens > 0 ? (
                        <Badge
                          variant='secondary'
                          className='font-num text-[10px]'
                        >
                          {tool.tokens}t
                        </Badge>
                      ) : null}
                    </div>
                  </div>
                ))
              )}
            </CardContent>
          </Card>
        </div>

        {/* Row 3: Trace Waterfall Table */}
        <Card className='overflow-hidden p-0'>
          <div className='flex flex-wrap items-center justify-between gap-3 border-b px-5 py-3.5'>
            <div className='flex flex-wrap items-center gap-3'>
              <div className='flex items-center gap-2'>
                <Layers className='h-4 w-4 text-[#C96442]' />
                <span className='text-sm font-semibold'>
                  全链路 Trace 执行流水
                </span>
              </div>

              <Tabs
                value={statusFilter}
                onValueChange={(v) => {
                  setStatusFilter(v)
                  setCurrentPage(1)
                }}
              >
                <TabsList className='h-8'>
                  <TabsTrigger value='all' className='h-6 px-2.5 text-xs'>
                    全部请求
                  </TabsTrigger>
                  <TabsTrigger value='error' className='h-6 px-2.5 text-xs'>
                    异常报错
                  </TabsTrigger>
                  <TabsTrigger
                    value='retried_fallback'
                    className='h-6 px-2.5 text-xs'
                  >
                    容灾切换
                  </TabsTrigger>
                  <TabsTrigger
                    value='interrupted'
                    className='h-6 px-2.5 text-xs'
                  >
                    HITL 挂起
                  </TabsTrigger>
                </TabsList>
              </Tabs>
            </div>

            <div className='relative w-full sm:w-64'>
              <Search className='pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground' />
              <Input
                value={searchQuery}
                onChange={(e) => {
                  setSearchQuery(e.target.value)
                  setCurrentPage(1)
                }}
                placeholder='搜索 Trace ID、模型或报错步骤...'
                className='h-8 pl-8 text-xs'
              />
            </div>
          </div>

          <Table>
            <TableHeader>
              <TableRow className='bg-[#FAF9F5]/80 hover:bg-[#FAF9F5]/80'>
                <TableHead className='w-[260px] text-xs'>
                  工作流与 Trace ID
                </TableHead>
                <TableHead className='text-xs'>入口摘要 / 失败定位</TableHead>
                <TableHead className='w-[110px] text-xs'>状态</TableHead>
                <TableHead className='w-[90px] text-xs'>Steps</TableHead>
                <TableHead className='w-[100px] text-xs'>总耗时</TableHead>
                <TableHead className='w-[155px] text-xs'>Token 消耗</TableHead>
                <TableHead className='w-[130px] text-xs'>时间</TableHead>
                <TableHead className='w-[125px] text-right text-xs'>
                  操作
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {isLoading ? (
                <TableRow>
                  <TableCell
                    colSpan={8}
                    className='py-10 text-center text-xs text-muted-foreground'
                  >
                    正在加载链路追踪数据...
                  </TableCell>
                </TableRow>
              ) : totalFiltered === 0 ? (
                <TableRow>
                  <TableCell
                    colSpan={8}
                    className='py-10 text-center text-xs text-muted-foreground'
                  >
                    当前筛选条件下暂无 Trace 记录
                  </TableCell>
                </TableRow>
              ) : (
                pagedTraces.map((trace) => {
                  const meta = getStatusMeta(trace.overall_status)
                  return (
                    <TableRow
                      key={trace.trace_id}
                      onClick={() => setSelectedTraceId(trace.trace_id)}
                      className='cursor-pointer hover:bg-[#FAF9F5]'
                    >
                      <TableCell>
                        <div className='font-medium text-stone-900'>
                          {trace.workflow_label}
                        </div>
                        <div className='mt-0.5 flex flex-wrap items-center gap-1.5'>
                          <code className='rounded bg-stone-100 px-1.5 py-0.5 font-mono text-[10px] text-stone-600'>
                            {trace.trace_id}
                          </code>
                          {trace.models[0] ? (
                            <span className='font-mono text-[10px] text-muted-foreground'>
                              {trace.models[0]}
                            </span>
                          ) : null}
                        </div>
                      </TableCell>

                      <TableCell className='max-w-[300px]'>
                        <div className='truncate text-xs text-stone-700'>
                          {trace.entry_summary || '—'}
                        </div>
                        {trace.failed_step ? (
                          <div className='mt-0.5 truncate font-mono text-[11px] text-rose-700'>
                            ✗ {trace.failed_step}
                            {trace.error_summary
                              ? ` · ${trace.error_summary}`
                              : ''}
                          </div>
                        ) : null}
                      </TableCell>

                      <TableCell>
                        <Badge variant='outline' className={meta.badgeClass}>
                          {meta.label}
                        </Badge>
                      </TableCell>

                      <TableCell className='font-num text-xs text-stone-700'>
                        {trace.span_count} spans
                      </TableCell>

                      <TableCell className='font-num text-xs font-medium text-stone-800'>
                        {trace.total_latency_ms} ms
                      </TableCell>

                      <TableCell className='font-num text-xs'>
                        <div className='text-stone-800'>
                          {trace.total_tokens.toLocaleString()} t
                        </div>
                        <div className='text-[11px] text-muted-foreground'>
                          in {trace.prompt_tokens} / out{' '}
                          {trace.completion_tokens}
                        </div>
                      </TableCell>

                      <TableCell className='font-num text-[11px] text-muted-foreground'>
                        {formatShortTime(trace.updated_at || trace.started_at)}
                      </TableCell>

                      <TableCell
                        className='text-right'
                        onClick={(e) => e.stopPropagation()}
                      >
                        <div className='flex items-center justify-end gap-1.5'>
                          <Button
                            size='sm'
                            variant='outline'
                            className='h-7 px-2.5 text-xs'
                            onClick={() => setSelectedTraceId(trace.trace_id)}
                          >
                            瀑布流
                          </Button>
                          {isInternal && trace.langfuse_url ? (
                            <Button
                              asChild
                              size='icon'
                              variant='ghost'
                              className='h-7 w-7 text-stone-500 hover:text-[#C96442]'
                              title='在 Langfuse 查看原始 Trace'
                            >
                              <a
                                href={trace.langfuse_url}
                                target='_blank'
                                rel='noreferrer noopener'
                              >
                                <ExternalLink className='h-3.5 w-3.5' />
                              </a>
                            </Button>
                          ) : null}
                        </div>
                      </TableCell>
                    </TableRow>
                  )
                })
              )}
            </TableBody>
          </Table>

          <div className='flex flex-wrap items-center justify-between gap-3 border-t border-stone-100 bg-[#FAF9F5]/60 px-5 py-3'>
            <div className='font-num text-xs text-muted-foreground'>
              共 {totalFiltered} 条链路 · 当前显示{' '}
              {totalFiltered === 0 ? 0 : pageStart + 1}–
              {Math.min(pageStart + pageSize, totalFiltered)} 条
            </div>

            <div className='flex flex-wrap items-center gap-3'>
              <div className='flex items-center gap-2 text-xs text-muted-foreground'>
                <span>每页显示</span>
                <Select
                  value={String(pageSize)}
                  onValueChange={(v) => {
                    setPageSize(Number(v))
                    setCurrentPage(1)
                  }}
                >
                  <SelectTrigger size='sm' className='h-8 w-[104px] bg-white text-xs'>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value='10'>10 条/页</SelectItem>
                    <SelectItem value='30'>30 条/页</SelectItem>
                    <SelectItem value='50'>50 条/页</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <span className='font-num text-xs text-stone-700'>
                第 {safePage} / {totalPages} 页
              </span>

              <div className='flex items-center gap-1'>
                <Button
                  type='button'
                  variant='outline'
                  size='icon'
                  className='h-8 w-8 bg-white'
                  disabled={safePage <= 1}
                  onClick={() => setCurrentPage(1)}
                  title='首页'
                >
                  <ChevronsLeft className='h-3.5 w-3.5' />
                </Button>
                <Button
                  type='button'
                  variant='outline'
                  size='icon'
                  className='h-8 w-8 bg-white'
                  disabled={safePage <= 1}
                  onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                  title='上一页'
                >
                  <ChevronLeft className='h-3.5 w-3.5' />
                </Button>
                <Button
                  type='button'
                  variant='outline'
                  size='icon'
                  className='h-8 w-8 bg-white'
                  disabled={safePage >= totalPages}
                  onClick={() =>
                    setCurrentPage((p) => Math.min(totalPages, p + 1))
                  }
                  title='下一页'
                >
                  <ChevronRight className='h-3.5 w-3.5' />
                </Button>
                <Button
                  type='button'
                  variant='outline'
                  size='icon'
                  className='h-8 w-8 bg-white'
                  disabled={safePage >= totalPages}
                  onClick={() => setCurrentPage(totalPages)}
                  title='末页'
                >
                  <ChevronsRight className='h-3.5 w-3.5' />
                </Button>
              </div>
            </div>
          </div>
        </Card>
          </TabsContent>

          {isInternal ? (
            <TabsContent value='evals' className='mt-0'>
              <GoldenEvalPanel />
            </TabsContent>
          ) : null}
        </Tabs>
      </Main>

      <TraceWaterfallDrawer
        trace={selectedTrace}
        isInternal={isInternal}
        onClose={() => setSelectedTraceId(null)}
      />
    </>
  )
}
