import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Download,
  Flame,
  Play,
  ShieldAlert,
  TrendingDown,
} from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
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

interface ReportsResponse {
  is_internal: boolean
  stats: {
    id: string
    stat_hour: string
    campaign_name: string
    channel_name: string
    billing_mode: string
    impressions: number
    clicks: number
    conversions: number
    spend: number
    channel_cost: number | null
    gross_profit: number | null
    roi: number
    cvr: number
    is_anomaly: boolean
    anomaly_tag: string | null
  }[]
  settlements: {
    id: string
    campaign_name: string
    period_start: string
    period_end: string
    channel_conversions: number
    advertiser_valid_conversions: number
    deduction_rate: number
    gross_amount: number
    net_payable: number
    channel_cost_amount: number | null
    net_profit: number | null
    status: string
    discrepancy_note: string
  }[]
  alerts: {
    id: string
    alert_type: string
    severity: string
    title: string
    diagnosis_brief: string
    status: string
    notified_webhook: boolean
    created_at: string
  }[]
}

export function ReportsPage() {
  const queryClient = useQueryClient()

  const { data } = useQuery({
    queryKey: ['reports-overview'],
    queryFn: async () => (await api.get<ReportsResponse>('/reports/overview')).data,
  })

  const injectMutation = useMutation({
    mutationFn: async (scenario: string) =>
      (await api.post('/reports/simulator/inject', { scenario })).data,
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['reports-overview'] })
      queryClient.invalidateQueries({ queryKey: ['dashboard-overview'] })
      queryClient.invalidateQueries({ queryKey: ['orchestrator-logs'] })
      queryClient.invalidateQueries({ queryKey: ['crm-leads'] })
      queryClient.invalidateQueries({ queryKey: ['notifications'] })
      const cnt = res.monitor?.anomalies_detected ?? 0
      if (cnt > 0) {
        toast.warning(
          `已注入异常流量！数据监控 Agent 捕获 ${cnt} 项异常并自动联动客户管理 Agent 生成风控 SOP（Trace: ${res.monitor.trace_id}）`
        )
      } else {
        toast.success(`正常放量数据已幂等入库（消耗 ¥${res.etl.spend}，转化 ${res.etl.conversions}）`)
      }
    },
    onError: () => toast.error('模拟注入失败'),
  })

  const settlementMutation = useMutation({
    mutationFn: async ({ id, status }: { id: string; status: string }) =>
      (await api.patch(`/reports/settlements/${id}`, { status })).data,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['reports-overview'] })
      toast.success('结算单状态已更新')
    },
  })

  const resolveAlertMutation = useMutation({
    mutationFn: async (id: string) => (await api.patch(`/reports/alerts/${id}/resolve`)).data,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['reports-overview'] })
      queryClient.invalidateQueries({ queryKey: ['notifications'] })
      toast.success('异常告警已标记处理完成')
    },
  })

  const handleExportCsv = async () => {
    try {
      const res = await api.get('/reports/export', { responseType: 'blob' })
      const url = window.URL.createObjectURL(new Blob([res.data]))
      const link = document.createElement('a')
      link.href = url
      link.setAttribute('download', 'adnexus-reports.csv')
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.URL.revokeObjectURL(url)
    } catch {
      toast.error('CSV 导出失败')
    }
  }

  return (
    <>
      <AdNexusHeader
        title='投放报表与结算核对'
        subtitle='小时级 ETL 幂等归因 · 结算核减双色对账条 · 流量异常模拟注入器'
        actions={
          <Button size='sm' variant='outline' className='h-8 rounded-lg text-xs' onClick={handleExportCsv}>
            <Download className='me-1.5 h-3.5 w-3.5' />
            导出 CSV
          </Button>
        }
      />

      <Main className='space-y-5'>
        {/* 紧凑单条实时流量沙盒控制坞 */}
        <div className='flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--brand-clay)]/25 bg-[var(--brand-clay-soft)]/50 px-4 py-2.5'>
          <div className='flex items-center gap-2 text-xs font-semibold'>
            <span className='flex h-6 w-6 items-center justify-center rounded-md bg-[var(--brand-clay)] text-white'>
              <Play className='h-3 w-3' />
            </span>
            <span>流量与异常沙盒控制台</span>
          </div>
          <div className='flex flex-wrap gap-2'>
            <Button
              size='sm'
              variant='destructive'
              className='h-7 rounded-lg text-xs'
              disabled={injectMutation.isPending}
              onClick={() => injectMutation.mutate('empty_spend_spike')}
            >
              <Flame className='me-1 h-3 w-3' />
              注入空耗突增
            </Button>
            <Button
              size='sm'
              variant='outline'
              className='h-7 rounded-lg bg-card text-xs'
              disabled={injectMutation.isPending}
              onClick={() => injectMutation.mutate('cvr_plunge')}
            >
              <TrendingDown className='me-1 h-3 w-3' />
              注入 CVR 暴跌
            </Button>
            <Button
              size='sm'
              variant='outline'
              className='h-7 rounded-lg bg-card text-xs'
              disabled={injectMutation.isPending}
              onClick={() => injectMutation.mutate('deduction_dispute')}
            >
              <ShieldAlert className='me-1 h-3 w-3' />
              注入 25% 核减争议
            </Button>
            <Button
              size='sm'
              className='h-7 rounded-lg text-xs'
              disabled={injectMutation.isPending}
              onClick={() => injectMutation.mutate('normal_burst')}
            >
              模拟正常放量
            </Button>
          </div>
        </div>

        <Tabs defaultValue='stats'>
          <TabsList>
            <TabsTrigger value='stats'>
              多维投放明细 <span className='ms-1 font-num text-[11px]'>({data?.stats.length ?? 0})</span>
            </TabsTrigger>
            <TabsTrigger value='settlements'>
              结算核减对账 <span className='ms-1 font-num text-[11px]'>({data?.settlements.length ?? 0})</span>
            </TabsTrigger>
            <TabsTrigger value='alerts'>
              Agent 异常简报 <span className='ms-1 font-num text-[11px]'>({data?.alerts.length ?? 0})</span>
            </TabsTrigger>
          </TabsList>

          <TabsContent value='stats' className='mt-4'>
            <Card>
              <CardContent className='pt-2'>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>投放计划</TableHead>
                      <TableHead>流量渠道</TableHead>
                      <TableHead className='text-right'>曝光 / 点击</TableHead>
                      <TableHead className='text-right'>转化 (CVR)</TableHead>
                      <TableHead className='text-right'>消耗</TableHead>
                      {data?.is_internal && <TableHead className='text-right'>渠道成本 / 毛利</TableHead>}
                      <TableHead className='text-right'>状态</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(data?.stats ?? []).slice(0, 25).map((row) => (
                      <TableRow key={row.id} className={row.is_anomaly ? 'bg-destructive/5' : ''}>
                        <TableCell className='text-xs font-medium'>{row.campaign_name}</TableCell>
                        <TableCell className='text-xs text-muted-foreground'>{row.channel_name}</TableCell>
                        <TableCell className='text-right font-num text-xs'>
                          {row.impressions.toLocaleString()} / {row.clicks.toLocaleString()}
                        </TableCell>
                        <TableCell className='text-right font-num text-xs'>
                          {row.conversions} <span className='text-muted-foreground'>({row.cvr}%)</span>
                        </TableCell>
                        <TableCell className='text-right font-num text-xs font-semibold'>
                          ¥{row.spend.toLocaleString()}
                        </TableCell>
                        {data?.is_internal && (
                          <TableCell className='text-right font-num text-xs'>
                            ¥{row.channel_cost?.toLocaleString()} /{' '}
                            <span className='font-semibold text-[var(--brand-sage)]'>
                              ¥{row.gross_profit?.toLocaleString()}
                            </span>
                          </TableCell>
                        )}
                        <TableCell className='text-right'>
                          {row.is_anomaly ? (
                            <Badge variant='destructive' className='font-num text-[10px]'>
                              {row.anomaly_tag}
                            </Badge>
                          ) : (
                            <Badge variant='outline' className='text-[10px]'>
                              正常
                            </Badge>
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value='settlements' className='mt-4'>
            <Card>
              <CardContent className='pt-2'>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>投放计划 & 账期</TableHead>
                      <TableHead className='w-64'>渠道上报 vs 甲方核定对比</TableHead>
                      <TableHead className='text-right'>核减率</TableHead>
                      <TableHead className='text-right'>应结金额</TableHead>
                      {data?.is_internal && <TableHead className='text-right'>联盟毛利</TableHead>}
                      <TableHead className='text-right'>对账操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(data?.settlements ?? []).map((st) => {
                      const validRatio = Math.min(
                        100,
                        Math.round((st.advertiser_valid_conversions / Math.max(st.channel_conversions, 1)) * 100)
                      )
                      const highDispute = st.deduction_rate >= 15
                      return (
                        <TableRow key={st.id} className={highDispute ? 'bg-destructive/5' : ''}>
                          <TableCell className='text-xs'>
                            <div className='font-semibold'>{st.campaign_name}</div>
                            <div className='font-num text-[11px] text-muted-foreground'>
                              {st.period_start} ~ {st.period_end}
                            </div>
                          </TableCell>
                          <TableCell>
                            <div className='space-y-1.5 text-xs'>
                              <div className='flex items-center justify-between font-num text-[11px]'>
                                <span>有效 {st.advertiser_valid_conversions}</span>
                                <span className='text-muted-foreground'>上报 {st.channel_conversions}</span>
                              </div>
                              <div className='h-2 w-full overflow-hidden rounded-full bg-destructive/25'>
                                <div
                                  className='h-full rounded-full bg-[var(--brand-sage)]'
                                  style={{ width: `${validRatio}%` }}
                                />
                              </div>
                            </div>
                          </TableCell>
                          <TableCell className='text-right'>
                            <Badge variant={highDispute ? 'destructive' : 'outline'} className='font-num'>
                              {st.deduction_rate}%
                            </Badge>
                          </TableCell>
                          <TableCell className='text-right font-num text-xs font-semibold'>
                            ¥{st.net_payable.toLocaleString()}
                          </TableCell>
                          {data?.is_internal && (
                            <TableCell className='text-right font-num text-xs font-semibold text-[var(--brand-sage)]'>
                              ¥{st.net_profit?.toLocaleString()}
                            </TableCell>
                          )}
                          <TableCell className='text-right'>
                            <div className='flex items-center justify-end gap-1.5'>
                              <Button
                                size='sm'
                                variant='outline'
                                className='h-7 text-[11px]'
                                onClick={() => settlementMutation.mutate({ id: st.id, status: 'confirmed' })}
                              >
                                确认
                              </Button>
                              <Button
                                size='sm'
                                variant='secondary'
                                className='h-7 text-[11px]'
                                onClick={() => settlementMutation.mutate({ id: st.id, status: 'disputed' })}
                              >
                                申诉
                              </Button>
                              <Badge variant='outline' className='text-[10px]'>
                                {st.status}
                              </Badge>
                            </div>
                          </TableCell>
                        </TableRow>
                      )
                    })}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value='alerts' className='mt-4 space-y-2.5'>
            {(data?.alerts ?? []).map((al) => (
              <Card key={al.id}>
                <CardContent className='flex flex-col gap-3 py-1 sm:flex-row sm:items-center sm:justify-between'>
                  <div className='space-y-1'>
                    <div className='flex items-center gap-2'>
                      <AlertTriangle className='h-4 w-4 text-destructive' />
                      <span className='text-sm font-semibold'>{al.title}</span>
                      <Badge variant={al.status === 'open' ? 'destructive' : 'secondary'} className='text-[10px]'>
                        {al.status}
                      </Badge>
                    </div>
                    <p className='text-xs text-muted-foreground'>{al.diagnosis_brief}</p>
                  </div>
                  {al.status === 'open' && (
                    <Button
                      size='sm'
                      variant='outline'
                      className='h-7 shrink-0 text-xs'
                      onClick={() => resolveAlertMutation.mutate(al.id)}
                    >
                      标记已处理
                    </Button>
                  )}
                </CardContent>
              </Card>
            ))}
          </TabsContent>
        </Tabs>
      </Main>
    </>
  )
}
