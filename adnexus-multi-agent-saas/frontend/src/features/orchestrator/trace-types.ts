export interface SpanErrorDetail {
  error_type?: string
  failed_step?: string
  error_message?: string
  traceback?: string
}

export interface SpanItem {
  id: number
  trace_id: string
  source_agent: string
  target_agent: string
  event_type: string
  span_type: string
  step_name: string
  status: string
  model_used?: string | null
  fallback_used: boolean
  latency_ms?: number | null
  langfuse_trace_id?: string | null
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  cached_tokens?: number
  estimated_cost_rmb: number
  payload: Record<string, unknown>
  input_payload?: Record<string, unknown> | null
  output_payload?: Record<string, unknown> | null
  error_detail?: SpanErrorDetail | null
  created_at?: string | null
  step_index: number
  offset_ms: number
  offset_pct: number
  width_pct: number
}

export interface TraceItem {
  trace_id: string
  langfuse_trace_id?: string | null
  langfuse_url?: string | null
  workflow_label: string
  entry_summary: string
  overall_status: 'success' | 'error' | 'retried_fallback' | 'interrupted' | string
  failed_step?: string | null
  error_summary?: string | null
  span_count: number
  total_latency_ms: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  cached_tokens?: number
  total_cost_rmb: number
  models: string[]
  started_at?: string | null
  updated_at?: string | null
  spans: SpanItem[]
}

export interface AgentMetricItem {
  spans: number
  avg_ms: number
  errors: number
  tokens: number
}

export interface ToolMetricItem {
  name: string
  calls: number
  errors: number
  avg_ms: number
  tokens: number
}

export interface ProviderBalanceInfo {
  supported: boolean
  provider?: string
  model?: string
  is_available?: boolean
  currency?: string
  currency_symbol?: string
  total_balance?: string
  topped_up_balance?: string
  granted_balance?: string
}

export interface ObservabilityOverview {
  is_internal: boolean
  langfuse: {
    online: boolean
    version?: string | null
    public_url: string
    project_id: string
  }
  provider_balance?: ProviderBalanceInfo | null
  kpis: {
    total_traces: number
    total_spans: number
    success_rate_pct: number
    error_traces: number
    failover_traces: number
    interrupted_traces: number
    p50_latency_ms: number
    p95_latency_ms: number
    avg_latency_ms: number
    total_prompt_tokens: number
    total_completion_tokens: number
    total_tokens: number
    total_cached_tokens?: number
    total_cache_miss_tokens?: number
    today_tokens?: number
    today_prompt_tokens?: number
    today_completion_tokens?: number
    today_cached_tokens?: number
    today_cache_miss_tokens?: number
    total_cost_rmb: number
  }
  agent_metrics: Record<string, AgentMetricItem>
  tool_metrics: ToolMetricItem[]
  traces: TraceItem[]
}

export const AGENT_LABELS: Record<string, string> = {
  orchestrator: '主控调度',
  sales: '商务谈判',
  tools: '工具/技能',
  monitor: '数据监控',
  crm: 'CRM 写回',
}

const STATUS_STYLE: Record<
  string,
  { label: string; badgeClass: string; barClass: string }
> = {
  success: {
    label: '执行成功',
    badgeClass: 'bg-emerald-50 text-[#167A4B] border-emerald-200',
    barClass: 'bg-[#167A4B]',
  },
  error: {
    label: '异常中断',
    badgeClass: 'bg-rose-50 text-rose-700 border-rose-200',
    barClass: 'bg-rose-600',
  },
  retried_fallback: {
    label: '容灾切换',
    badgeClass: 'bg-amber-50 text-amber-800 border-amber-200',
    barClass: 'bg-amber-500',
  },
  interrupted: {
    label: 'HITL 挂起',
    badgeClass: 'bg-orange-50 text-[#C96442] border-orange-200',
    barClass: 'bg-[#C96442]',
  },
}

export function getStatusMeta(status: string) {
  return (
    STATUS_STYLE[status] ?? {
      label: status || '未知状态',
      badgeClass: 'bg-stone-100 text-stone-700 border-stone-200',
      barClass: 'bg-stone-500',
    }
  )
}
