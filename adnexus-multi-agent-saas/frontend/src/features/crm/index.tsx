import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, Brain, CheckCircle2, Clock } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Textarea } from '@/components/ui/textarea'
import { AdNexusHeader } from '@/components/layout/adnexus-header'
import { Main } from '@/components/layout/main'

interface SOPItem {
  id: string
  title: string
  action_type: string
  due_at: string
  status: 'pending' | 'completed' | 'overdue'
  assigned_agent: string
  notes: string
}

interface LeadItem {
  id: string
  company_name: string
  contact_name: string
  product_category: string
  billing_mode: string
  target_quote: number
  daily_budget: number
  kpi_target: string
  intent_level: string
  tags: string[]
  long_term_memory: string
  risk_level: string
  stage: string
  days_to_expire: number | null
  sops: SOPItem[]
}

function RenewalRing({ days }: { days: number | null }) {
  if (days === null) return null
  const clamped = Math.max(0, Math.min(90, days))
  const pct = clamped / 90
  const r = 14
  const c = 2 * Math.PI * r
  const offset = c * (1 - pct)
  const urgent = days <= 15

  return (
    <div className='relative flex h-9 w-9 shrink-0 items-center justify-center' title={`合同剩余 ${days} 天`}>
      <svg width='36' height='36' viewBox='0 0 36 36' className='-rotate-90'>
        <circle cx='18' cy='18' r={r} fill='none' stroke='var(--secondary)' strokeWidth='3' />
        <circle
          cx='18'
          cy='18'
          r={r}
          fill='none'
          stroke={urgent ? 'var(--destructive)' : 'var(--brand-sage)'}
          strokeWidth='3'
          strokeDasharray={c}
          strokeDashoffset={offset}
          strokeLinecap='round'
        />
      </svg>
      <span className={`absolute font-num text-[10px] font-semibold ${urgent ? 'text-destructive' : ''}`}>
        {days}d
      </span>
    </div>
  )
}

export function CrmPage() {
  const queryClient = useQueryClient()
  const [selectedLeadId, setSelectedLeadId] = useState<string>('')
  const [editingLeadId, setEditingLeadId] = useState<string | null>(null)
  const [memoryDraft, setMemoryDraft] = useState('')

  const { data } = useQuery({
    queryKey: ['crm-leads'],
    queryFn: async () => (await api.get<{ leads: LeadItem[] }>('/crm/leads')).data,
  })

  const leads = data?.leads ?? []
  const activeLead = leads.find((l) => l.id === selectedLeadId) ?? leads[0]

  const sopMutation = useMutation({
    mutationFn: async ({ sopId, status }: { sopId: string; status: string }) =>
      (await api.patch(`/crm/sops/${sopId}`, { status })).data,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['crm-leads'] })
      queryClient.invalidateQueries({ queryKey: ['notifications'] })
      toast.success('跟进 SOP 状态已更新')
    },
  })

  const memoryMutation = useMutation({
    mutationFn: async ({ leadId, text }: { leadId: string; text: string }) =>
      (await api.patch(`/crm/leads/${leadId}`, { long_term_memory: text })).data,
    onSuccess: () => {
      setEditingLeadId(null)
      queryClient.invalidateQueries({ queryKey: ['crm-leads'] })
      toast.success('客户长期记忆摘要已更新')
    },
  })

  return (
    <>
      <AdNexusHeader
        title='客户 CRM 与跟进 SOP'
        subtitle='主从式客户健康度视图 · 合同到期圆环预警 · 长期记忆摘要 · 自动化 SOP 时间轴'
      />

      <Main className='h-[calc(100svh-4.5rem)] min-h-0 pb-3'>
        <div className='grid h-full min-h-0 gap-4 lg:grid-cols-12'>
          {/* 左侧：客户健康度名录 */}
          <Card className='flex min-h-0 flex-col gap-0 overflow-hidden p-0 lg:col-span-5'>
            <CardHeader className='border-b px-4 py-3'>
              <CardTitle className='flex items-center justify-between text-xs font-semibold uppercase tracking-wider text-muted-foreground'>
                <span>客户健康度名录</span>
                <span className='font-num'>{leads.length} 家</span>
              </CardTitle>
            </CardHeader>
            <div className='min-h-0 flex-1 divide-y divide-border/70 overflow-y-auto'>
              {leads.map((lead) => {
                const isSelected = lead.id === activeLead?.id
                return (
                  <button
                    key={lead.id}
                    type='button'
                    onClick={() => {
                      setSelectedLeadId(lead.id)
                      setEditingLeadId(null)
                    }}
                    className={`flex w-full items-center justify-between gap-3 px-4 py-3.5 text-start transition-colors hover:bg-secondary/60 ${
                      isSelected ? 'bg-secondary/90' : ''
                    }`}
                  >
                    <div className='min-w-0 flex-1 space-y-1'>
                      <div className='flex items-center gap-2'>
                        <span
                          className={`h-2 w-2 shrink-0 rounded-full ${
                            lead.risk_level === 'high'
                              ? 'bg-destructive animate-pulse'
                              : 'bg-[var(--brand-sage)]'
                          }`}
                        />
                        <span className='truncate text-sm font-semibold'>{lead.company_name}</span>
                        <Badge variant='outline' className='shrink-0 font-num text-[10px]'>
                          {lead.intent_level}级
                        </Badge>
                      </div>
                      <div className='flex items-center gap-3 font-num text-[11px] text-muted-foreground'>
                        <span>
                          {lead.product_category} · {lead.billing_mode}
                        </span>
                        <span>日预算 ¥{lead.daily_budget.toLocaleString()}</span>
                      </div>
                    </div>
                    <RenewalRing days={lead.days_to_expire} />
                  </button>
                )
              })}
            </div>
          </Card>

          {/* 右侧：选中客户深度档案与 SOP 时间轴 */}
          <Card className='flex min-h-0 flex-col gap-0 overflow-hidden p-0 lg:col-span-7'>
            {activeLead ? (
              <>
                <CardHeader className='border-b px-5 py-3.5'>
                  <div className='flex flex-wrap items-center justify-between gap-2'>
                    <div className='space-y-1'>
                      <div className='flex items-center gap-2'>
                        <CardTitle className='text-base font-semibold'>
                          {activeLead.company_name}
                        </CardTitle>
                        <Badge
                          variant={activeLead.risk_level === 'high' ? 'destructive' : 'outline'}
                          className='text-[10px]'
                        >
                          {activeLead.risk_level === 'high' ? '高风险预警' : '状态健康'}
                        </Badge>
                      </div>
                      <div className='flex flex-wrap gap-1.5'>
                        {activeLead.tags.map((t) => (
                          <Badge key={t} variant='secondary' className='text-[10px]'>
                            {t}
                          </Badge>
                        ))}
                      </div>
                    </div>
                    <div className='text-right'>
                      <div className='text-[11px] text-muted-foreground'>目标报价 / 日预算</div>
                      <div className='font-num text-sm font-semibold'>
                        {activeLead.billing_mode === 'CPS'
                          ? `${activeLead.target_quote}%`
                          : `¥${activeLead.target_quote}`}{' '}
                        · ¥{activeLead.daily_budget.toLocaleString()}
                      </div>
                    </div>
                  </div>
                </CardHeader>

                <div className='min-h-0 flex-1 space-y-5 overflow-y-auto p-5'>
                  {/* 长期记忆卡 */}
                  <div className='space-y-2 rounded-xl border bg-secondary/30 p-3.5'>
                    <div className='flex items-center justify-between'>
                      <span className='flex items-center gap-1.5 text-xs font-semibold'>
                        <Brain className='h-3.5 w-3.5 text-[var(--brand-clay)]' />
                        长期记忆摘要（跨周期对话自动注入）
                      </span>
                      {editingLeadId !== activeLead.id && (
                        <Button
                          size='sm'
                          variant='ghost'
                          className='h-6 text-xs'
                          onClick={() => {
                            setEditingLeadId(activeLead.id)
                            setMemoryDraft(activeLead.long_term_memory)
                          }}
                        >
                          编辑
                        </Button>
                      )}
                    </div>
                    {editingLeadId === activeLead.id ? (
                      <div className='space-y-2'>
                        <Textarea
                          rows={3}
                          value={memoryDraft}
                          onChange={(e) => setMemoryDraft(e.target.value)}
                        />
                        <div className='flex gap-2'>
                          <Button
                            size='sm'
                            className='h-7 text-xs'
                            onClick={() =>
                              memoryMutation.mutate({ leadId: activeLead.id, text: memoryDraft })
                            }
                          >
                            保存记忆
                          </Button>
                          <Button
                            size='sm'
                            variant='outline'
                            className='h-7 text-xs'
                            onClick={() => setEditingLeadId(null)}
                          >
                            取消
                          </Button>
                        </div>
                      </div>
                    ) : (
                      <p className='text-xs leading-relaxed text-muted-foreground'>
                        {activeLead.long_term_memory || '暂无记忆摘要'}
                      </p>
                    )}
                  </div>

                  {/* 垂直时间轴 SOP 清单 */}
                  <div className='space-y-3'>
                    <div className='flex items-center justify-between text-xs'>
                      <span className='font-semibold'>自动化跟进 SOP 时间轴</span>
                      <span className='font-num text-muted-foreground'>
                        {activeLead.sops.filter((s) => s.status === 'completed').length} /{' '}
                        {activeLead.sops.length} 已完成
                      </span>
                    </div>

                    {activeLead.sops.length === 0 ? (
                      <p className='rounded-xl border border-dashed p-4 text-center text-xs text-muted-foreground'>
                        暂无排期跟进任务
                      </p>
                    ) : (
                      <div className='relative space-y-3 ps-4 before:absolute before:top-2 before:bottom-2 before:left-1.5 before:w-px before:bg-border'>
                        {activeLead.sops.map((sop) => {
                          const done = sop.status === 'completed'
                          const overdue = sop.status === 'overdue'
                          return (
                            <div
                              key={sop.id}
                              className='relative flex items-start justify-between gap-3 rounded-xl border bg-background/80 p-3 text-xs'
                            >
                              <span
                                className={`absolute top-4 -left-[13px] flex h-3 w-3 items-center justify-center rounded-full border-2 border-card ${
                                  done
                                    ? 'bg-[var(--brand-sage)]'
                                    : overdue
                                      ? 'bg-destructive'
                                      : 'bg-amber-500'
                                }`}
                              />
                              <div className='space-y-1'>
                                <div className='flex items-center gap-1.5 font-semibold'>
                                  {done ? (
                                    <CheckCircle2 className='h-3.5 w-3.5 text-[var(--brand-sage)]' />
                                  ) : overdue ? (
                                    <AlertCircle className='h-3.5 w-3.5 text-destructive' />
                                  ) : (
                                    <Clock className='h-3.5 w-3.5 text-amber-500' />
                                  )}
                                  <span className={done ? 'line-through opacity-60' : ''}>
                                    {sop.title}
                                  </span>
                                </div>
                                <p className='text-[11px] text-muted-foreground'>{sop.notes}</p>
                              </div>
                              <Button
                                size='sm'
                                variant={done ? 'outline' : 'default'}
                                className='h-7 shrink-0 text-[11px]'
                                onClick={() =>
                                  sopMutation.mutate({
                                    sopId: sop.id,
                                    status: done ? 'pending' : 'completed',
                                  })
                                }
                              >
                                {done ? '重启' : '完成'}
                              </Button>
                            </div>
                          )
                        })}
                      </div>
                    )}
                  </div>
                </div>
              </>
            ) : (
              <CardContent className='flex h-full items-center justify-center text-xs text-muted-foreground'>
                暂无客户档案
              </CardContent>
            )}
          </Card>
        </div>
      </Main>
    </>
  )
}
