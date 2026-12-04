import { useId } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  Bot,
  ChevronRight,
  ShieldCheck,
} from 'lucide-react'
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { api } from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { AdNexusHeader } from '@/components/layout/adnexus-header'
import { Main } from '@/components/layout/main'

interface OverviewResponse {
  actor_role: string
  is_internal: boolean
  tenant_name: string
  model_status: {
    llm_configured: boolean
    siliconflow_configured: boolean
    primary_model: string
  }
  kpis: {
    total_impressions: number
    total_clicks: number
    total_conversions: number
    avg_cvr: number
    total_spend: number
    total_channel_cost: number | null
    total_gross_profit: number | null
    profit_margin: number | null
    active_campaigns: number
    open_alerts: number
    pending_approvals: number
    pending_sops: number
  }
  trend: {
    date: string
    spend: number
    conversions: number
    gross_profit: number
  }[]
  funnel: { stage: string; count: number }[]
  recent_alerts: {
    id: string
    alert_type: string
    severity: string
    title: string
    diagnosis_brief: string
    status: string
    created_at: string
  }[]
}

function MiniSparkline({
  values,
  stroke,
}: {
  values: number[]
  stroke: string
}) {
  const gradId = useId()
  const series = values.length >= 2 ? values : [10, 14, 12, 18, 16, 22]
  const min = Math.min(...series)
  const max = Math.max(...series)
  const range = max - min || 1
  const w = 108
  const h = 34
  const pad = 3

  const pts = series.map((v, i) => {
    const x = pad + (i / (series.length - 1)) * (w - pad * 2)
    const y = h - pad - ((v - min) / range) * (h - pad * 2)
    return `${x.toFixed(1)},${y.toFixed(1)}`
  })

  const linePoints = pts.join(' ')
  const areaPath = `M ${pts[0]} L ${pts.join(' L ')} L ${w - pad},${h} L ${pad},${h} Z`

  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} className='shrink-0 overflow-visible'>
      <defs>
        <linearGradient id={gradId} x1='0' y1='0' x2='0' y2='1'>
          <stop offset='0%' stopColor={stroke} stopOpacity='0.28' />
          <stop offset='100%' stopColor={stroke} stopOpacity='0.0' />
        </linearGradient>
      </defs>
      <path d={areaPath} fill={`url(#${gradId})`} />
      <polyline
        fill='none'
        stroke={stroke}
        strokeWidth='1.75'
        strokeLinecap='round'
        strokeLinejoin='round'
        points={linePoints}
      />
    </svg>
  )
}

function EditorialTooltip({
  active,
  payload,
  label,
  isInternal,
}: {
  active?: boolean
  payload?: { dataKey: string; value: number; color: string; name: string }[]
  label?: string
  isInternal?: boolean
}) {
  if (!active || !payload?.length) return null
  const spend = payload.find((p) => p.dataKey === 'spend')?.value ?? 0
  const profit = payload.find((p) => p.dataKey === 'gross_profit')?.value ?? 0
  const margin = spend > 0 ? ((profit / spend) * 100).toFixed(1) : '0.0'

  return (
    <div className='rounded-xl border border-border/90 bg-popover/95 px-3.5 py-2.5 text-xs shadow-lg backdrop-blur-md'>
      <div className='mb-1.5 font-medium text-muted-foreground'>{label}</div>
      <div className='space-y-1'>
        {payload.map((entry) => (
          <div key={entry.dataKey} className='flex items-center justify-between gap-5'>
            <span className='flex items-center gap-1.5 text-foreground/85'>
              <span className='h-2 w-2 rounded-full' style={{ backgroundColor: entry.color }} />
              {entry.name}
            </span>
            <span className='font-num font-semibold text-foreground'>
              ¥{Number(entry.value).toLocaleString()}
            </span>
          </div>
        ))}
        {isInternal && (
          <div className='mt-1 flex items-center justify-between border-t border-border/60 pt-1 text-[11px] text-muted-foreground'>
            <span>当日毛利率</span>
            <span className='font-num font-medium text-[var(--brand-sage)]'>{margin}%</span>
          </div>
        )}
      </div>
    </div>
  )
}

export function Dashboard() {
  const { data, isLoading } = useQuery({
    queryKey: ['dashboard-overview'],
    queryFn: async () => (await api.get<OverviewResponse>('/dashboard/overview')).data,
  })

  const kpis = data?.kpis
  const trend = data?.trend ?? []
  const spendSeries = trend.map((t) => t.spend)
  const convSeries = trend.map((t) => t.conversions)
  const profitSeries = trend.map((t) => t.gross_profit)
  const funnel = data?.funnel ?? []
  const funnelMax = Math.max(...funnel.map((f) => f.count), 1)
  const riskCount = (kpis?.open_alerts ?? 0) + (kpis?.pending_approvals ?? 0)

  return (
    <>
      <AdNexusHeader
        title='运营总览'
        subtitle='全盘广告联盟消耗、净毛利、Agent 自动流转漏斗与异常风险总览'
        actions={
          <Button asChild size='sm' className='h-8 rounded-lg text-xs'>
            <Link to='/chat-desk'>
              进入商务工作台
              <ArrowUpRight className='ms-1 h-3.5 w-3.5' />
            </Link>
          </Button>
        }
      />

      <Main className='space-y-5'>
        {data && !data.model_status.llm_configured && (
          <div className='flex items-center justify-between gap-3 rounded-xl border border-amber-500/30 bg-amber-500/5 px-4 py-2 text-xs'>
            <span className='flex items-center gap-2 text-amber-700 dark:text-amber-300'>
              <Bot className='h-3.5 w-3.5' />
              当前处于规则兜底模式，配置 DeepSeek / 硅基流动 Key 后可开启全量推理
            </span>
            <Button asChild size='sm' variant='outline' className='h-7 text-xs'>
              <Link to='/settings-rules'>去配置</Link>
            </Button>
          </div>
        )}

        {/* 4 个高密度行政级 KPI 卡 */}
        <div className='grid gap-4 sm:grid-cols-2 xl:grid-cols-4'>
          <Card>
            <CardContent className='flex items-end justify-between gap-3 pt-1'>
              <div className='space-y-1.5'>
                <span className='text-xs font-medium text-muted-foreground'>累计消耗金额</span>
                <div className='font-num text-2xl font-semibold tracking-tight'>
                  ¥{isLoading ? '--' : (kpis?.total_spend ?? 0).toLocaleString()}
                </div>
                <div className='flex items-center gap-1.5 text-[11px] text-muted-foreground'>
                  <span className='inline-flex items-center rounded-full bg-[var(--brand-clay-soft)] px-1.5 py-0.5 font-num font-medium text-[var(--brand-clay)]'>
                    {kpis?.active_campaigns ?? 0} 活跃计划
                  </span>
                  <span>14D 累计</span>
                </div>
              </div>
              <MiniSparkline values={spendSeries} stroke='#c96442' />
            </CardContent>
          </Card>

          <Card>
            <CardContent className='flex items-end justify-between gap-3 pt-1'>
              <div className='space-y-1.5'>
                <span className='text-xs font-medium text-muted-foreground'>累计有效转化</span>
                <div className='font-num text-2xl font-semibold tracking-tight'>
                  {isLoading ? '--' : (kpis?.total_conversions ?? 0).toLocaleString()}
                </div>
                <div className='flex items-center gap-1.5 text-[11px] text-muted-foreground'>
                  <span className='inline-flex items-center rounded-full bg-secondary px-1.5 py-0.5 font-num font-medium text-foreground'>
                    CVR {kpis?.avg_cvr ?? 0}%
                  </span>
                  <span>点击归因</span>
                </div>
              </div>
              <MiniSparkline values={convSeries} stroke='#3b6e8c' />
            </CardContent>
          </Card>

          {data?.is_internal ? (
            <Card>
              <CardContent className='flex items-end justify-between gap-3 pt-1'>
                <div className='space-y-1.5'>
                  <span className='text-xs font-medium text-muted-foreground'>联盟净毛利</span>
                  <div className='font-num text-2xl font-semibold tracking-tight text-[var(--brand-sage)]'>
                    ¥{(kpis?.total_gross_profit ?? 0).toLocaleString()}
                  </div>
                  <div className='flex items-center gap-1.5 text-[11px] text-muted-foreground'>
                    <span className='inline-flex items-center rounded-full bg-[var(--brand-sage-soft)] px-1.5 py-0.5 font-num font-medium text-[var(--brand-sage)]'>
                      毛利率 {kpis?.profit_margin ?? 0}%
                    </span>
                    <span>内部专属</span>
                  </div>
                </div>
                <MiniSparkline values={profitSeries} stroke='#167a4b' />
              </CardContent>
            </Card>
          ) : (
            <Card>
              <CardContent className='flex items-center justify-between gap-3 pt-1'>
                <div className='space-y-1.5'>
                  <span className='text-xs font-medium text-muted-foreground'>租户数据隔离</span>
                  <div className='flex items-center gap-1.5 text-lg font-semibold text-[var(--brand-sage)]'>
                    <ShieldCheck className='h-5 w-5' />
                    PG18 RLS 已启用
                  </div>
                  <p className='text-[11px] text-muted-foreground'>
                    渠道底价与毛利已自动脱敏
                  </p>
                </div>
              </CardContent>
            </Card>
          )}

          <Card>
            <CardContent className='flex items-end justify-between gap-3 pt-1'>
              <div className='space-y-1.5'>
                <span className='text-xs font-medium text-muted-foreground'>风控与待特批</span>
                <div className='font-num text-2xl font-semibold tracking-tight'>
                  {riskCount}
                </div>
                <div className='flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground'>
                  <span className='inline-flex items-center rounded-full bg-destructive/10 px-1.5 py-0.5 font-num font-medium text-destructive'>
                    告警 {kpis?.open_alerts ?? 0}
                  </span>
                  <span className='font-num'>特批 {kpis?.pending_approvals ?? 0}</span>
                  <span className='font-num'>· SOP {kpis?.pending_sops ?? 0}</span>
                </div>
              </div>
              <Link
                to='/reports'
                className='mb-0.5 inline-flex items-center gap-0.5 text-xs font-medium text-[var(--brand-clay)] hover:underline'
              >
                处理
                <ChevronRight className='h-3.5 w-3.5' />
              </Link>
            </CardContent>
          </Card>
        </div>

        {/* 主图表 + 阶梯转化漏斗 */}
        <div className='grid gap-4 lg:grid-cols-12'>
          <Card className='lg:col-span-7'>
            <CardHeader className='flex flex-row items-center justify-between pb-1'>
              <div>
                <CardTitle className='text-sm font-semibold'>近 14 天投放消耗与毛利走势</CardTitle>
              </div>
              <div className='flex items-center gap-3 text-[11px] text-muted-foreground'>
                <span className='flex items-center gap-1.5'>
                  <span className='h-2 w-2 rounded-full bg-[#c96442]' />
                  投放消耗
                </span>
                {data?.is_internal && (
                  <span className='flex items-center gap-1.5'>
                    <span className='h-2 w-2 rounded-full bg-[#167a4b]' />
                    净毛利
                  </span>
                )}
              </div>
            </CardHeader>
            <CardContent className='h-72 pt-2'>
              <ResponsiveContainer width='100%' height='100%'>
                <AreaChart data={trend} margin={{ top: 8, right: 8, left: -12, bottom: 0 }}>
                  <defs>
                    <linearGradient id='spendGrad' x1='0' y1='0' x2='0' y2='1'>
                      <stop offset='5%' stopColor='#c96442' stopOpacity={0.22} />
                      <stop offset='95%' stopColor='#c96442' stopOpacity={0.0} />
                    </linearGradient>
                    <linearGradient id='profitGrad' x1='0' y1='0' x2='0' y2='1'>
                      <stop offset='5%' stopColor='#167a4b' stopOpacity={0.22} />
                      <stop offset='95%' stopColor='#167a4b' stopOpacity={0.0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid vertical={false} strokeDasharray='3 3' stroke='var(--border)' />
                  <XAxis
                    dataKey='date'
                    axisLine={false}
                    tickLine={false}
                    tick={{ fontSize: 11, fill: 'var(--muted-foreground)' }}
                  />
                  <YAxis
                    axisLine={false}
                    tickLine={false}
                    tick={{ fontSize: 11, fill: 'var(--muted-foreground)' }}
                    tickFormatter={(v: number) => (v >= 1000 ? `¥${(v / 1000).toFixed(0)}k` : `¥${v}`)}
                  />
                  <Tooltip content={<EditorialTooltip isInternal={data?.is_internal} />} />
                  <Area
                    type='monotone'
                    dataKey='spend'
                    name='投放消耗'
                    stroke='#c96442'
                    strokeWidth={2}
                    fill='url(#spendGrad)'
                  />
                  {data?.is_internal && (
                    <Area
                      type='monotone'
                      dataKey='gross_profit'
                      name='联盟毛利'
                      stroke='#167a4b'
                      strokeWidth={2}
                      fill='url(#profitGrad)'
                    />
                  )}
                </AreaChart>
              </ResponsiveContainer>
            </CardContent>
          </Card>

          <Card className='lg:col-span-5'>
            <CardHeader className='flex flex-row items-center justify-between pb-1'>
              <CardTitle className='text-sm font-semibold'>多 Agent 商务流转漏斗</CardTitle>
              <span className='text-[11px] text-muted-foreground'>线索 → 建档 → 在投</span>
            </CardHeader>
            <CardContent className='space-y-3 pt-2'>
              {funnel.map((item, idx) => {
                const widthPct = Math.max(Math.round((item.count / funnelMax) * 100), 14)
                const prev = idx > 0 ? funnel[idx - 1].count : null
                const stepConv = prev && prev > 0 ? Math.round((item.count / prev) * 100) : null
                return (
                  <div key={item.stage} className='space-y-1.5'>
                    {stepConv !== null && (
                      <div className='flex items-center gap-2 ps-6 text-[10px] text-muted-foreground'>
                        <ArrowDownRight className='h-3 w-3 text-[var(--brand-clay)]' />
                        <span className='font-num'>流转转化 {stepConv}%</span>
                      </div>
                    )}
                    <div className='flex items-center justify-between text-xs'>
                      <span className='flex items-center gap-2 font-medium'>
                        <span className='flex h-5 w-5 items-center justify-center rounded-md bg-secondary font-num text-[11px] font-semibold'>
                          {idx + 1}
                        </span>
                        {item.stage}
                      </span>
                      <span className='font-num text-sm font-semibold'>{item.count}</span>
                    </div>
                    <div className='h-2 w-full overflow-hidden rounded-full bg-secondary'>
                      <div
                        className='h-full rounded-full transition-all duration-500'
                        style={{
                          width: `${widthPct}%`,
                          backgroundColor: idx === 0 ? '#1f1e1b' : idx === 1 ? '#c96442' : idx === 2 ? '#d97706' : '#167a4b',
                        }}
                      />
                    </div>
                  </div>
                )
              })}
            </CardContent>
          </Card>
        </div>

        {/* 紧凑型风控异常事件条 */}
        <Card>
          <CardHeader className='flex flex-row items-center justify-between pb-1'>
            <CardTitle className='flex items-center gap-2 text-sm font-semibold'>
              <AlertTriangle className='h-4 w-4 text-[var(--brand-clay)]' />
              实时风控与数据异常监控流
            </CardTitle>
            <Link
              to='/reports'
              className='inline-flex items-center gap-1 text-xs font-medium text-muted-foreground hover:text-foreground'
            >
              流量沙盒注入
              <ChevronRight className='h-3.5 w-3.5' />
            </Link>
          </CardHeader>
          <CardContent>
            {(data?.recent_alerts ?? []).length === 0 ? (
              <p className='py-4 text-center text-xs text-muted-foreground'>当前全盘投放指标平稳，无未处理告警</p>
            ) : (
              <div className='divide-y divide-border/70'>
                {data?.recent_alerts.map((alert) => (
                  <div
                    key={alert.id}
                    className='flex flex-col justify-between gap-2 py-2.5 sm:flex-row sm:items-center'
                  >
                    <div className='flex min-w-0 items-center gap-2.5'>
                      <span
                        className={`h-2 w-2 shrink-0 rounded-full ${
                          alert.status === 'open'
                            ? alert.severity === 'critical'
                              ? 'bg-destructive animate-pulse'
                              : 'bg-amber-500'
                            : 'bg-muted-foreground/40'
                        }`}
                      />
                      <Badge variant='outline' className='shrink-0 font-num text-[10px]'>
                        {alert.alert_type}
                      </Badge>
                      <span className='truncate text-xs font-medium'>{alert.title}</span>
                    </div>
                    <div className='flex shrink-0 items-center gap-3 ps-4 sm:ps-0'>
                      <span className='hidden max-w-xs truncate text-[11px] text-muted-foreground xl:inline'>
                        {alert.diagnosis_brief}
                      </span>
                      <Badge
                        variant={alert.status === 'open' ? 'destructive' : 'secondary'}
                        className='text-[10px]'
                      >
                        {alert.status === 'open' ? '待处理' : '已解决'}
                      </Badge>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      </Main>
    </>
  )
}
