import { useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Cpu,
  ExternalLink,
  Layers,
  PauseCircle,
  RefreshCw,
  Terminal,
  Wrench,
} from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { cn } from '@/lib/utils'
import {
  AGENT_LABELS,
  getStatusMeta,
  type SpanItem,
  type TraceItem,
} from './trace-types'

function formatJsonBlock(value: unknown): string {
  if (value === null || value === undefined) return '— 暂无记录 —'
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

function formatTimestamp(iso?: string | null): string {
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

function getDefaultSpanId(spans: SpanItem[]): number | null {
  const errSpan = spans.find((s) => s.status === 'error')
  if (errSpan) return errSpan.id
  const fallbackSpan = spans.find((s) => s.fallback_used)
  if (fallbackSpan) return fallbackSpan.id
  return spans[0]?.id ?? null
}

function TraceWaterfallBody({
  trace,
  isInternal,
}: {
  trace: TraceItem
  isInternal: boolean
}) {
  const [selectedSpanId, setSelectedSpanId] = useState<number | null>(() =>
    getDefaultSpanId(trace.spans),
  )

  const selectedSpan =
    trace.spans.find((s) => s.id === selectedSpanId) ?? trace.spans[0] ?? null
  const traceMeta = getStatusMeta(trace.overall_status)

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3.5 overflow-y-auto px-6 pb-6 pt-3 lg:overflow-hidden">
      {/* Top KPI + Deep Link Header */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 rounded-xl border border-stone-200/80 bg-[#FAF9F5] px-4 py-3">
        <div className="flex flex-wrap items-center gap-3 text-xs text-stone-600">
          <Badge variant="outline" className={traceMeta.badgeClass}>
            {traceMeta.label}
          </Badge>
          <span className="inline-flex items-center gap-1 font-num">
            <Layers className="h-3.5 w-3.5 text-stone-400" />
            {trace.span_count} Steps
          </span>
          <span className="inline-flex items-center gap-1 font-num">
            <Clock className="h-3.5 w-3.5 text-stone-400" />
            {trace.total_latency_ms} ms
          </span>
          <span className="inline-flex items-center gap-1 font-num">
            <Cpu className="h-3.5 w-3.5 text-stone-400" />
            {trace.total_tokens.toLocaleString()} tokens
            <span className="text-stone-400">
              ({trace.prompt_tokens} in / {trace.completion_tokens} out
              {trace.cached_tokens
                ? ` · 缓存 ${trace.cached_tokens.toLocaleString()}`
                : ''}
              )
            </span>
          </span>
        </div>

        {isInternal && trace.langfuse_url ? (
          <Button
            asChild
            size="sm"
            variant="outline"
            className="h-8 border-stone-300 bg-white text-xs font-medium text-stone-800 hover:bg-stone-50"
          >
            <a
              href={trace.langfuse_url}
              target="_blank"
              rel="noreferrer noopener"
            >
              在 Langfuse 查看原始 Trace
              <ExternalLink className="ml-1.5 h-3.5 w-3.5 text-[#C96442]" />
            </a>
          </Button>
        ) : null}
      </div>

      {/* Crimson Error Diagnostic Banner */}
      {trace.overall_status === 'error' ? (
        <div className="shrink-0 rounded-xl border border-rose-200 bg-rose-50/90 px-4 py-3 text-rose-900">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-2 text-sm font-semibold">
                <span>异常报错定位：</span>
                <code className="rounded bg-rose-100 px-1.5 py-0.5 font-mono text-xs text-rose-800">
                  {trace.failed_step || '未知步骤'}
                </code>
              </div>
              {trace.error_summary ? (
                <p className="break-words text-xs leading-relaxed text-rose-800">
                  {trace.error_summary}
                </p>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}

      {/* Split View: Gantt Waterfall Left + Span Inspector Right */}
      <div className="grid grid-cols-1 gap-4 lg:min-h-0 lg:flex-1 lg:grid-cols-12 lg:grid-rows-[minmax(0,1fr)]">
        {/* Left: Multi-step Gantt Waterfall */}
        <div className="flex flex-col overflow-hidden rounded-xl border border-stone-200/80 bg-white lg:col-span-5 lg:h-full lg:min-h-0">
          <div className="flex shrink-0 items-center justify-between border-b border-stone-100 px-4 py-2.5">
            <span className="text-xs font-semibold uppercase tracking-wide text-stone-700">
              执行时序瀑布流 (Timeline)
            </span>
            <span className="font-num text-[11px] text-stone-400">
              总计 {trace.total_latency_ms} ms
            </span>
          </div>

          <div className="divide-y divide-stone-100 lg:min-h-0 lg:flex-1 lg:overflow-y-auto">
            {trace.spans.map((span) => {
              const spanMeta = getStatusMeta(span.status)
              const isSelected = selectedSpan?.id === span.id
              const barLeft = Math.min(Math.max(span.offset_pct ?? 0, 0), 94)
              const barWidth = Math.max(span.width_pct ?? 6, 4)

              return (
                <button
                  key={span.id}
                  type="button"
                  onClick={() => setSelectedSpanId(span.id)}
                  className={cn(
                    'w-full px-3.5 py-2.5 text-left transition-colors hover:bg-[#FAF9F5]',
                    isSelected && 'bg-[#FAF9F5] ring-1 ring-inset ring-[#C96442]/40',
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-1.5">
                      {span.status === 'error' ? (
                        <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-rose-600" />
                      ) : span.status === 'retried_fallback' ? (
                        <RefreshCw className="h-3.5 w-3.5 shrink-0 text-amber-600" />
                      ) : span.status === 'interrupted' ? (
                        <PauseCircle className="h-3.5 w-3.5 shrink-0 text-[#C96442]" />
                      ) : (
                        <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-[#167A4B]" />
                      )}
                      <span className="truncate text-xs font-medium text-stone-900">
                        {span.step_index}. {span.step_name}
                      </span>
                    </div>
                    <span className="shrink-0 font-num text-[11px] text-stone-500">
                      {span.latency_ms ?? 0} ms
                    </span>
                  </div>

                  <div className="mt-1 flex items-center justify-between gap-2 text-[11px] text-stone-500">
                    <span className="truncate">
                      {AGENT_LABELS[span.source_agent] ?? span.source_agent} →{' '}
                      {AGENT_LABELS[span.target_agent] ?? span.target_agent}
                    </span>
                    <div className="flex shrink-0 items-center gap-1.5">
                      <span className="rounded bg-stone-100 px-1.5 py-0.5 font-mono text-[10px] text-stone-600">
                        {span.span_type}
                      </span>
                      {span.total_tokens > 0 ? (
                        <span className="font-num text-[10px] text-stone-500">
                          {span.total_tokens}t
                        </span>
                      ) : null}
                    </div>
                  </div>

                  {/* Proportional Waterfall Gantt Bar */}
                  <div className="relative mt-2 h-2 w-full overflow-hidden rounded-full bg-stone-100">
                    <div
                      className={cn(
                        'absolute top-0 h-full rounded-full transition-all',
                        spanMeta.barClass,
                      )}
                      style={{
                        left: `${barLeft}%`,
                        width: `${Math.min(barWidth, 100 - barLeft)}%`,
                      }}
                    />
                  </div>
                </button>
              )
            })}
          </div>
        </div>

        {/* Right: Selected Span Payload & Error Inspector */}
        <div className="flex flex-col overflow-hidden rounded-xl border border-stone-200/80 bg-white lg:col-span-7 lg:h-full lg:min-h-0">
          {selectedSpan ? (
            <>
              <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-stone-100 px-4 py-2.5">
                <div className="flex min-w-0 items-center gap-2">
                  <Wrench className="h-3.5 w-3.5 shrink-0 text-[#C96442]" />
                  <span className="truncate text-sm font-semibold text-stone-900">
                    {selectedSpan.step_name}
                  </span>
                </div>
                <Badge
                  variant="outline"
                  className={getStatusMeta(selectedSpan.status).badgeClass}
                >
                  {getStatusMeta(selectedSpan.status).label}
                </Badge>
              </div>

              <div className="space-y-4 p-4 text-xs lg:min-h-0 lg:flex-1 lg:overflow-y-auto">
                {/* Span Metadata Grid */}
                <div className="grid grid-cols-2 gap-2.5 rounded-lg border border-stone-100 bg-[#FAF9F5] p-3 sm:grid-cols-3">
                  <div>
                    <div className="text-[11px] text-stone-400">调用路径</div>
                    <div className="mt-0.5 font-medium text-stone-800">
                      {AGENT_LABELS[selectedSpan.source_agent] ??
                        selectedSpan.source_agent}{' '}
                      →{' '}
                      {AGENT_LABELS[selectedSpan.target_agent] ??
                        selectedSpan.target_agent}
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] text-stone-400">
                      模型 / 容灾标记
                    </div>
                    <div className="mt-0.5 font-mono text-[11px] text-stone-800">
                      {selectedSpan.model_used || '非 LLM 步骤'}
                      {selectedSpan.fallback_used ? ' (Failover)' : ''}
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] text-stone-400">耗时与时间</div>
                    <div className="mt-0.5 font-num text-stone-800">
                      {selectedSpan.latency_ms ?? 0} ms ·{' '}
                      {formatTimestamp(selectedSpan.created_at)}
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] text-stone-400">Token 明细</div>
                    <div className="mt-0.5 font-num text-stone-800">
                      {selectedSpan.prompt_tokens} in /{' '}
                      {selectedSpan.completion_tokens} out (共{' '}
                      {selectedSpan.total_tokens})
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] text-stone-400">
                      缓存命中 (Cache Hit)
                    </div>
                    <div className="mt-0.5 font-num font-medium text-stone-900">
                      {selectedSpan.cached_tokens
                        ? `${selectedSpan.cached_tokens.toLocaleString()} tokens`
                        : '0 tokens'}
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] text-stone-400">Span 类型</div>
                    <div className="mt-0.5 font-mono text-[11px] text-stone-700">
                      {selectedSpan.span_type} / {selectedSpan.event_type}
                    </div>
                  </div>
                </div>

                {/* Error Detail / Traceback */}
                {selectedSpan.error_detail ? (
                  <div className="space-y-2 rounded-lg border border-rose-200 bg-rose-50/70 p-3">
                    <div className="flex items-center gap-1.5 font-semibold text-rose-800">
                      <Terminal className="h-3.5 w-3.5" />
                      <span>
                        报错详情 ({selectedSpan.error_detail.error_type || 'Error'})
                      </span>
                    </div>
                    {selectedSpan.error_detail.error_message ? (
                      <div className="rounded bg-white/80 px-2.5 py-1.5 font-mono text-[11px] text-rose-900">
                        {selectedSpan.error_detail.error_message}
                      </div>
                    ) : null}
                    {selectedSpan.error_detail.traceback ? (
                      <pre className="max-h-40 overflow-auto rounded bg-stone-900 p-2.5 font-mono text-[11px] leading-relaxed text-rose-200">
                        {selectedSpan.error_detail.traceback}
                      </pre>
                    ) : null}
                  </div>
                ) : null}

                {/* Input Payload */}
                <div className="space-y-1.5">
                  <div className="text-[11px] font-semibold uppercase tracking-wide text-stone-500">
                    Input 参数快照 (input_payload)
                  </div>
                  <pre className="max-h-48 overflow-auto rounded-lg border border-stone-200 bg-stone-50 p-3 font-mono text-[11px] leading-relaxed text-stone-800">
                    {formatJsonBlock(
                      selectedSpan.input_payload ?? selectedSpan.payload,
                    )}
                  </pre>
                </div>

                {/* Output Payload */}
                <div className="space-y-1.5">
                  <div className="text-[11px] font-semibold uppercase tracking-wide text-stone-500">
                    Output 返回结果 (output_payload)
                  </div>
                  <pre className="max-h-48 overflow-auto rounded-lg border border-stone-200 bg-stone-50 p-3 font-mono text-[11px] leading-relaxed text-stone-800">
                    {formatJsonBlock(selectedSpan.output_payload)}
                  </pre>
                </div>
              </div>
            </>
          ) : (
            <div className="flex flex-1 items-center justify-center p-8 text-sm text-stone-400">
              点击左侧瀑布流步骤查看参数、返回结果与报错堆栈
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

export function TraceWaterfallDrawer({
  trace,
  isInternal,
  onClose,
}: {
  trace: TraceItem | null
  isInternal: boolean
  onClose: () => void
}) {
  return (
    <Sheet open={Boolean(trace)} onOpenChange={(open) => !open && onClose()}>
      <SheetContent
        side="right"
        className="flex h-dvh w-full flex-col gap-0 overflow-hidden border-l border-stone-200 bg-white p-0 sm:max-w-4xl"
      >
        <SheetHeader className="shrink-0 border-b border-stone-100 px-6 py-4">
          <div className="flex flex-wrap items-center gap-2 pr-8">
            <SheetTitle className="text-base font-semibold text-stone-900">
              {trace?.workflow_label || '链路瀑布流详情'}
            </SheetTitle>
            {trace ? (
              <code className="rounded bg-stone-100 px-2 py-0.5 font-mono text-[11px] text-stone-600">
                {trace.trace_id}
              </code>
            ) : null}
          </div>
          <SheetDescription className="truncate text-xs text-stone-500">
            {trace?.entry_summary ||
              '检查每一步 Agent 调度、工具入参、Token 消耗与耗时瀑布流'}
          </SheetDescription>
        </SheetHeader>

        {trace ? (
          <TraceWaterfallBody
            key={`${trace.trace_id}-${trace.span_count}`}
            trace={trace}
            isInternal={isInternal}
          />
        ) : null}
      </SheetContent>
    </Sheet>
  )
}
