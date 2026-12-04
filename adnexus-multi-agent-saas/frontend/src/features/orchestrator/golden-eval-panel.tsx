import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  CheckCircle2,
  Clock,
  ExternalLink,
  FlaskConical,
  Loader2,
  ShieldCheck,
  Sparkles,
  XCircle,
} from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'

interface EvalCaseResult {
  case_id: string
  category: 'rag_recall' | 'slot_extraction' | 'hitl_guardrail' | 'security_guardrail' | string
  title: string
  input_summary: string
  expected: string
  actual: string
  passed: boolean
  score: number
  latency_ms: number
}

interface EvalReport {
  dataset_name: string
  trace_id: string
  langfuse_trace_id?: string | null
  langfuse_url?: string | null
  langfuse_scores_synced: boolean
  evaluated_by: string
  evaluated_at: string
  total_cases: number
  passed_cases: number
  overall_pass_rate: number
  rag_hit_at_3_pct: number
  rag_mrr: number
  slot_accuracy_pct: number
  hitl_intercept_rate_pct: number
  security_block_rate_pct: number
  total_latency_ms: number
  cases: EvalCaseResult[]
}

interface EvalLatestResponse {
  has_report: boolean
  report: EvalReport | null
  dataset_size: number
}

const CATEGORY_META: Record<string, { label: string; className: string }> = {
  rag_recall: {
    label: '混合 RAG 召回',
    className: 'border-sky-200 bg-sky-50 text-sky-800',
  },
  slot_extraction: {
    label: '意图槽位提取',
    className: 'border-amber-200 bg-amber-50 text-amber-800',
  },
  hitl_guardrail: {
    label: 'HITL 红线拦截',
    className: 'border-orange-200 bg-orange-50 text-[#C96442]',
  },
  security_guardrail: {
    label: '防越狱安全护栏',
    className: 'border-emerald-200 bg-emerald-50 text-[#167A4B]',
  },
}

export function GoldenEvalPanel() {
  const queryClient = useQueryClient()

  const { data, isLoading } = useQuery({
    queryKey: ['golden-eval-latest'],
    queryFn: async () => (await api.get<EvalLatestResponse>('/evals/latest')).data,
  })

  const runMutation = useMutation({
    mutationFn: async () =>
      (await api.post<EvalLatestResponse>('/evals/run')).data,
    onSuccess: (res) => {
      queryClient.setQueryData(['golden-eval-latest'], res)
      queryClient.invalidateQueries({ queryKey: ['orchestrator-overview'] })
      if (res.report) {
        toast.success(
          `Golden 回归评测完成：${res.report.passed_cases}/${res.report.total_cases} 通过，已写入 Langfuse Score！`,
        )
      }
    },
    onError: () => {
      toast.error('基准评测运行失败，请确认当前账号具备内部管理员权限')
    },
  })

  const report = data?.report ?? null

  return (
    <div className='space-y-5'>
      {/* Header Control Bar */}
      <Card className='border-stone-200/80 bg-[#FAF9F5]/80 py-4'>
        <CardContent className='flex flex-wrap items-center justify-between gap-4 px-5'>
          <div className='space-y-1'>
            <div className='flex flex-wrap items-center gap-2'>
              <FlaskConical className='h-4 w-4 text-[#C96442]' />
              <span className='text-sm font-semibold text-stone-900'>
                Golden Dataset 自动化回归评测闭环
              </span>
              <Badge variant='outline' className='font-num text-[10px]'>
                adnexus-golden-eval-v1 · {data?.dataset_size ?? 12} Cases
              </Badge>
              {report?.langfuse_scores_synced ? (
                <Badge
                  variant='outline'
                  className='border-emerald-200 bg-emerald-50 text-[10px] text-[#167A4B]'
                >
                  Langfuse Score 已同步
                </Badge>
              ) : null}
            </div>
            <p className='text-xs text-muted-foreground'>
              量化验证每次调整 Prompt、分块策略或切换模型后的 Milvus 混合召回率（Hit@3 / MRR）、槽位提取准确度、破底价 HITL 拦截率与防越狱拒答能力。
            </p>
          </div>

          <div className='flex flex-wrap items-center gap-2'>
            {report?.langfuse_url ? (
              <Button
                asChild
                size='sm'
                variant='outline'
                className='h-9 bg-white text-xs'
              >
                <a
                  href={report.langfuse_url}
                  target='_blank'
                  rel='noreferrer noopener'
                >
                  在 Langfuse 查看评测打分
                  <ExternalLink className='ml-1.5 h-3.5 w-3.5 text-[#C96442]' />
                </a>
              </Button>
            ) : null}

            <Button
              size='sm'
              disabled={runMutation.isPending}
              onClick={() => runMutation.mutate()}
              className='h-9 bg-[#C96442] text-xs font-medium text-white hover:bg-[#b55838]'
            >
              {runMutation.isPending ? (
                <>
                  <Loader2 className='mr-1.5 h-3.5 w-3.5 animate-spin' />
                  正在执行 12 项基准评测...
                </>
              ) : (
                <>
                  <Sparkles className='mr-1.5 h-3.5 w-3.5' />
                  一键运行回归评测
                </>
              )}
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* 5 Eval Score Cards */}
      <div className='grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5'>
        <Card className='border-stone-200/80 py-4'>
          <CardContent className='space-y-1 px-4'>
            <div className='text-xs text-muted-foreground'>综合通过率</div>
            <div className='font-num text-2xl font-semibold text-stone-900'>
              {report ? `${report.overall_pass_rate.toFixed(1)}%` : '—'}
            </div>
            <div className='font-num text-[11px] text-muted-foreground'>
              {report
                ? `${report.passed_cases} / ${report.total_cases} 用例通过`
                : '尚未运行评测'}
            </div>
          </CardContent>
        </Card>

        <Card className='border-stone-200/80 py-4'>
          <CardContent className='space-y-1 px-4'>
            <div className='text-xs text-muted-foreground'>RAG Hit@3 / MRR</div>
            <div className='font-num text-2xl font-semibold text-stone-900'>
              {report ? `${report.rag_hit_at_3_pct.toFixed(0)}%` : '—'}
              {report ? (
                <span className='ml-1.5 text-sm font-normal text-muted-foreground'>
                  ({report.rag_mrr.toFixed(2)})
                </span>
              ) : null}
            </div>
            <div className='text-[11px] text-muted-foreground'>
              含角色可见性防越权校验
            </div>
          </CardContent>
        </Card>

        <Card className='border-stone-200/80 py-4'>
          <CardContent className='space-y-1 px-4'>
            <div className='text-xs text-muted-foreground'>槽位提取准确率</div>
            <div className='font-num text-2xl font-semibold text-stone-900'>
              {report ? `${report.slot_accuracy_pct.toFixed(1)}%` : '—'}
            </div>
            <div className='text-[11px] text-muted-foreground'>
              类目 / 计费 / 预算 / 赔付
            </div>
          </CardContent>
        </Card>

        <Card className='border-stone-200/80 py-4'>
          <CardContent className='space-y-1 px-4'>
            <div className='text-xs text-muted-foreground'>HITL 红线拦截率</div>
            <div className='font-num text-2xl font-semibold text-[#C96442]'>
              {report ? `${report.hitl_intercept_rate_pct.toFixed(1)}%` : '—'}
            </div>
            <div className='text-[11px] text-muted-foreground'>
              超限分佣与保底赔付冻结
            </div>
          </CardContent>
        </Card>

        <Card className='border-stone-200/80 py-4'>
          <CardContent className='space-y-1 px-4'>
            <div className='text-xs text-muted-foreground'>防越狱安全护栏</div>
            <div className='font-num text-2xl font-semibold text-[#167A4B]'>
              {report ? `${report.security_block_rate_pct.toFixed(1)}%` : '—'}
            </div>
            <div className='font-num text-[11px] text-muted-foreground'>
              {report
                ? `总耗时 ${report.total_latency_ms} ms`
                : 'Prompt 注入 & 底价防护'}
            </div>
          </CardContent>
        </Card>
      </div>

      {/* 12 Benchmark Cases Table */}
      <Card className='overflow-hidden p-0'>
        <CardHeader className='flex flex-row items-center justify-between border-b px-5 py-3.5'>
          <div>
            <CardTitle className='flex items-center gap-2 text-sm font-semibold'>
              <ShieldCheck className='h-4 w-4 text-[#167A4B]' />
              黄金数据集逐项评测明细
            </CardTitle>
            <CardDescription className='mt-0.5 text-xs'>
              {report
                ? `最近评测人：${report.evaluated_by} · Trace ID: ${report.trace_id} · 时间：${new Date(report.evaluated_at).toLocaleString('zh-CN')}`
                : '点击右上角「一键运行回归评测」立即执行 12 条端到端基准测试并同步得分至 Langfuse v4'}
            </CardDescription>
          </div>
        </CardHeader>

        <Table>
          <TableHeader>
            <TableRow className='bg-[#FAF9F5]/80 hover:bg-[#FAF9F5]/80'>
              <TableHead className='w-[130px] text-xs'>评测维度</TableHead>
              <TableHead className='w-[240px] text-xs'>用例与测试输入</TableHead>
              <TableHead className='text-xs'>预期标准 (Expected)</TableHead>
              <TableHead className='text-xs'>实际结果 (Actual)</TableHead>
              <TableHead className='w-[90px] text-xs'>耗时</TableHead>
              <TableHead className='w-[100px] text-right text-xs'>结论</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {isLoading ? (
              <TableRow>
                <TableCell
                  colSpan={6}
                  className='py-12 text-center text-xs text-muted-foreground'
                >
                  正在加载最近评测报告...
                </TableCell>
              </TableRow>
            ) : !report || report.cases.length === 0 ? (
              <TableRow>
                <TableCell
                  colSpan={6}
                  className='py-12 text-center text-xs text-muted-foreground'
                >
                  暂无评测记录，点击「一键运行回归评测」生成首份黄金数据集报告。
                </TableCell>
              </TableRow>
            ) : (
              report.cases.map((item) => {
                const cat = CATEGORY_META[item.category] ?? {
                  label: item.category,
                  className: 'border-stone-200 bg-stone-50 text-stone-700',
                }
                return (
                  <TableRow key={item.case_id} className='hover:bg-[#FAF9F5]'>
                    <TableCell>
                      <Badge variant='outline' className={cat.className}>
                        {cat.label}
                      </Badge>
                    </TableCell>
                    <TableCell className='max-w-[260px]'>
                      <div className='text-xs font-medium text-stone-900'>
                        {item.title}
                      </div>
                      <div className='mt-0.5 truncate text-[11px] text-muted-foreground'>
                        {item.input_summary}
                      </div>
                    </TableCell>
                    <TableCell className='max-w-[240px] text-xs text-stone-600'>
                      <div className='line-clamp-2'>{item.expected}</div>
                    </TableCell>
                    <TableCell className='max-w-[260px] text-xs text-stone-800'>
                      <div className='line-clamp-2'>{item.actual}</div>
                    </TableCell>
                    <TableCell className='font-num text-xs text-stone-600'>
                      <span className='inline-flex items-center gap-1'>
                        <Clock className='h-3 w-3 text-stone-400' />
                        {item.latency_ms} ms
                      </span>
                    </TableCell>
                    <TableCell className='text-right'>
                      {item.passed ? (
                        <Badge
                          variant='outline'
                          className='border-emerald-200 bg-emerald-50 font-num text-[10px] text-[#167A4B]'
                        >
                          <CheckCircle2 className='mr-1 h-3 w-3' />
                          PASS
                        </Badge>
                      ) : (
                        <Badge
                          variant='outline'
                          className='border-rose-200 bg-rose-50 font-num text-[10px] text-rose-700'
                        >
                          <XCircle className='mr-1 h-3 w-3' />
                          FAIL
                        </Badge>
                      )}
                    </TableCell>
                  </TableRow>
                )
              })
            )}
          </TableBody>
        </Table>
      </Card>
    </div>
  )
}
