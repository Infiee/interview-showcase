import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ArrowRight, BookOpenText, Key, PlugZap, RefreshCw, ShieldCheck, Sliders } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { AdNexusHeader } from '@/components/layout/adnexus-header'
import { Main } from '@/components/layout/main'
import { McpServerTab } from './mcp-server-tab'

interface SettingsOverview {
  is_internal: boolean
  llm_config: {
    llm_primary_base_url: string
    llm_primary_api_key_masked: string
    llm_primary_configured: boolean
    llm_primary_model: string
    llm_fallback_base_url: string
    llm_fallback_api_key_masked: string
    llm_fallback_configured: boolean
    llm_fallback_model: string
    siliconflow_base_url: string
    siliconflow_api_key_masked: string
    siliconflow_configured: boolean
    embedding_model: string
    rerank_model: string
    feishu_webhook_url: string
  }
  sales_prompt: string
  thresholds: {
    empty_spend_threshold: number
    cvr_drop_ratio_threshold: number
    deduction_rate_threshold: number
    renewal_warning_days: number
  }
  knowledge_docs: {
    id: string
    title: string
    category: string
    content: string
    chunk_count: number
    milvus_synced: boolean
  }[]
  pricing_policies: {
    id: string
    product_category: string
    billing_mode: string
    standard_quote: number
    bd_limit_quote: number
    channel_floor_quote: number
    min_daily_budget: number
    settlement_cycle: string
    notes: string
  }[]
  tenants: {
    id: string
    name: string
    code: string
    plan_tier: string
    monthly_quota_chats: number
    used_chats: number
  }[]
  audit_logs: {
    id: string
    actor_name: string
    actor_role: string
    action: string
    resource_type: string
    created_at: string
  }[]
}

interface SettingsDrafts {
  primaryUrl: string
  primaryModel: string
  fallbackUrl: string
  fallbackModel: string
  webhookUrl: string
  salesPrompt: string
  emptySpendTh: string
  cvrDropTh: string
  deductionTh: string
  renewalDays: string
}

export function SettingsRulesPage() {
  const queryClient = useQueryClient()
  const { data } = useQuery({
    queryKey: ['settings-overview'],
    queryFn: async () => (await api.get<SettingsOverview>('/settings/overview')).data,
  })

  const [drafts, setDrafts] = useState<Partial<SettingsDrafts>>({})
  const [primaryKey, setPrimaryKey] = useState('')
  const [fallbackKey, setFallbackKey] = useState('')
  const [sfKey, setSfKey] = useState('')
  const [testConnResult, setTestConnResult] = useState<Record<string, { ok: boolean; model?: string; latency_ms?: number; error?: string }> | null>(null)

  const primaryUrl = drafts.primaryUrl ?? data?.llm_config.llm_primary_base_url ?? ''
  const primaryModel = drafts.primaryModel ?? data?.llm_config.llm_primary_model ?? ''
  const fallbackUrl = drafts.fallbackUrl ?? data?.llm_config.llm_fallback_base_url ?? ''
  const fallbackModel = drafts.fallbackModel ?? data?.llm_config.llm_fallback_model ?? ''
  const webhookUrl = drafts.webhookUrl ?? data?.llm_config.feishu_webhook_url ?? ''
  const salesPrompt = drafts.salesPrompt ?? data?.sales_prompt ?? ''
  const emptySpendTh = drafts.emptySpendTh ?? String(data?.thresholds.empty_spend_threshold ?? 500)
  const cvrDropTh = drafts.cvrDropTh ?? String(data?.thresholds.cvr_drop_ratio_threshold ?? 0.45)
  const deductionTh = drafts.deductionTh ?? String(data?.thresholds.deduction_rate_threshold ?? 15)
  const renewalDays = drafts.renewalDays ?? String(data?.thresholds.renewal_warning_days ?? 15)

  function updateDraft<K extends keyof SettingsDrafts>(field: K, value: SettingsDrafts[K]) {
    setDrafts((prev) => ({ ...prev, [field]: value }))
  }

  const saveLlmMutation = useMutation({
    mutationFn: async () =>
      (
        await api.put('/settings/llm-config', {
          llm_primary_base_url: primaryUrl,
          llm_primary_api_key: primaryKey || undefined,
          llm_primary_model: primaryModel,
          llm_fallback_base_url: fallbackUrl,
          llm_fallback_api_key: fallbackKey || undefined,
          llm_fallback_model: fallbackModel,
          siliconflow_api_key: sfKey || undefined,
          feishu_webhook_url: webhookUrl,
        })
      ).data,
    onSuccess: () => {
      setPrimaryKey('')
      setFallbackKey('')
      setSfKey('')
      queryClient.invalidateQueries({ queryKey: ['settings-overview'] })
      queryClient.invalidateQueries({ queryKey: ['dashboard-overview'] })
      toast.success('模型与硅基流动配置已保存热生效！')
    },
  })

  const testConnMutation = useMutation({
    mutationFn: async () => (await api.post('/settings/test-llm')).data,
    onSuccess: (res) => {
      setTestConnResult(res)
      toast.success('连接探测完成')
    },
  })

  const rebuildMilvusMutation = useMutation({
    mutationFn: async () => (await api.post('/knowledge/rebuild-index')).data,
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['settings-overview'] })
      queryClient.invalidateQueries({ queryKey: ['knowledge-overview'] })
      toast.success(`已重建 ${res.rebuilt_docs} 份文档的 Milvus 混合索引（向量源：${res.embed_source}）`)
    },
  })

  const saveRulesMutation = useMutation({
    mutationFn: async () =>
      (
        await api.put('/settings/rules', {
          sales_prompt: salesPrompt,
          empty_spend_threshold: Number(emptySpendTh),
          cvr_drop_ratio_threshold: Number(cvrDropTh),
          deduction_rate_threshold: Number(deductionTh),
          renewal_warning_days: Number(renewalDays),
        })
      ).data,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['settings-overview'] })
      toast.success('Agent 话术 SOP 与风控阈值已热更新生效！')
    },
  })

  return (
    <>
      <AdNexusHeader
        title='模型网关与业务规则'
        subtitle='主备大模型容灾配置 · 刊例毛利带 · 话术与阈值热更新 · 多租户审计'
      />

      <Main>
        <Tabs defaultValue='llm'>
          <TabsList className='flex-wrap'>
            <TabsTrigger value='llm'>
              <Key className='me-1.5 h-3.5 w-3.5' />
              模型与硅基流动 API
            </TabsTrigger>
            <TabsTrigger value='pricing'>刊例毛利安全带</TabsTrigger>
            <TabsTrigger value='rules'>
              <Sliders className='me-1.5 h-3.5 w-3.5' />
              话术 SOP 与阈值
            </TabsTrigger>
            <TabsTrigger value='audit'>
              <ShieldCheck className='me-1.5 h-3.5 w-3.5' />
              多租户与审计
            </TabsTrigger>
            <TabsTrigger value='mcp'>
              <PlugZap className='me-1.5 h-3.5 w-3.5' />
              MCP 标准协议
            </TabsTrigger>
          </TabsList>

          {/* Tab 1: 模型配置 */}
          <TabsContent value='llm' className='mt-4 space-y-4'>
            <Card>
              <CardHeader>
                <CardTitle className='text-sm font-semibold'>主备大模型容灾 & 硅基流动 RAG 密钥配置</CardTitle>
                <CardDescription className='text-xs'>
                  页面修改即刻持久化到 PostgreSQL，无需重启容器
                </CardDescription>
              </CardHeader>
              <CardContent className='space-y-4'>
                <div className='grid gap-4 md:grid-cols-3'>
                  <div className='space-y-1.5'>
                    <Label className='text-xs'>主大模型 Base URL</Label>
                    <Input className='font-num text-xs' value={primaryUrl} onChange={(e) => updateDraft('primaryUrl', e.target.value)} />
                  </div>
                  <div className='space-y-1.5'>
                    <Label className='text-xs'>主模型名称</Label>
                    <Input className='font-num text-xs' value={primaryModel} onChange={(e) => updateDraft('primaryModel', e.target.value)} />
                  </div>
                  <div className='space-y-1.5'>
                    <Label className='text-xs'>
                      主模型 API Key{' '}
                      <Badge variant='outline' className='ms-1 font-num text-[10px]'>
                        {data?.llm_config.llm_primary_configured
                          ? `已配置 ${data.llm_config.llm_primary_api_key_masked}`
                          : '未配置'}
                      </Badge>
                    </Label>
                    <Input
                      type='password'
                      placeholder='sk-...'
                      value={primaryKey}
                      onChange={(e) => setPrimaryKey(e.target.value)}
                    />
                  </div>
                </div>

                <div className='grid gap-4 md:grid-cols-3'>
                  <div className='space-y-1.5'>
                    <Label className='text-xs'>备用容灾 Base URL</Label>
                    <Input className='font-num text-xs' value={fallbackUrl} onChange={(e) => updateDraft('fallbackUrl', e.target.value)} />
                  </div>
                  <div className='space-y-1.5'>
                    <Label className='text-xs'>备用模型名称</Label>
                    <Input className='font-num text-xs' value={fallbackModel} onChange={(e) => updateDraft('fallbackModel', e.target.value)} />
                  </div>
                  <div className='space-y-1.5'>
                    <Label className='text-xs'>
                      备用 API Key{' '}
                      <Badge variant='outline' className='ms-1 font-num text-[10px]'>
                        {data?.llm_config.llm_fallback_configured
                          ? `已配置 ${data.llm_config.llm_fallback_api_key_masked}`
                          : '未配置'}
                      </Badge>
                    </Label>
                    <Input
                      type='password'
                      placeholder='sk-...'
                      value={fallbackKey}
                      onChange={(e) => setFallbackKey(e.target.value)}
                    />
                  </div>
                </div>

                <div className='grid gap-4 md:grid-cols-2'>
                  <div className='space-y-1.5'>
                    <Label className='text-xs'>
                      硅基流动 Key（BAAI/bge-m3 + bge-reranker-v2-m3）{' '}
                      <Badge variant='outline' className='ms-1 font-num text-[10px]'>
                        {data?.llm_config.siliconflow_configured
                          ? `已配置 ${data.llm_config.siliconflow_api_key_masked}`
                          : '未配置'}
                      </Badge>
                    </Label>
                    <Input
                      type='password'
                      placeholder='sk-...'
                      value={sfKey}
                      onChange={(e) => setSfKey(e.target.value)}
                    />
                  </div>
                  <div className='space-y-1.5'>
                    <Label className='text-xs'>飞书 / 企微异常告警 Webhook（可选）</Label>
                    <Input
                      className='font-num text-xs'
                      placeholder='https://open.feishu.cn/open-apis/bot/v2/hook/...'
                      value={webhookUrl}
                      onChange={(e) => updateDraft('webhookUrl', e.target.value)}
                    />
                  </div>
                </div>

                <div className='flex flex-wrap gap-2.5 pt-1'>
                  <Button size='sm' onClick={() => saveLlmMutation.mutate()} disabled={saveLlmMutation.isPending}>
                    保存模型配置
                  </Button>
                  <Button
                    size='sm'
                    variant='outline'
                    onClick={() => testConnMutation.mutate()}
                    disabled={testConnMutation.isPending}
                  >
                    测试连通性
                  </Button>
                  <Button
                    size='sm'
                    variant='secondary'
                    onClick={() => rebuildMilvusMutation.mutate()}
                    disabled={rebuildMilvusMutation.isPending}
                  >
                    <RefreshCw className='me-1.5 h-3.5 w-3.5' />
                    重建 Milvus bge-m3 索引
                  </Button>
                </div>

                {testConnResult && (
                  <div className='grid gap-3 pt-1 sm:grid-cols-2'>
                    {Object.entries(testConnResult).map(([key, val]) => (
                      <div
                        key={key}
                        className='flex items-center justify-between rounded-xl border bg-secondary/40 px-3.5 py-2.5 text-xs'
                      >
                        <div>
                          <div className='font-semibold'>{val.model ?? key}</div>
                          <div className='text-[11px] text-muted-foreground'>
                            {val.ok ? '连通正常' : val.error}
                          </div>
                        </div>
                        <Badge variant={val.ok ? 'outline' : 'destructive'} className='font-num'>
                          {val.ok ? `${val.latency_ms}ms` : '失败'}
                        </Badge>
                      </div>
                    ))}
                  </div>
                )}
                <div className='flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border/80 bg-secondary/40 px-4 py-3 text-xs'>
                  <div className='flex items-center gap-2.5'>
                    <BookOpenText className='h-4 w-4 text-[var(--brand-clay)]' />
                    <div>
                      <div className='font-semibold text-foreground'>Milvus 知识库管理与混合 RAG 实验台已升级为独立核心模块</div>
                      <div className='text-[11px] text-muted-foreground'>
                        支持四路检索消融对比、Chunk 切片透视与流式角标溯源问答
                      </div>
                    </div>
                  </div>
                  <Button asChild size='sm' variant='outline'>
                    <Link to='/knowledge-rag'>
                      前往知识库与混合 RAG 中心
                      <ArrowRight className='ms-1.5 h-3.5 w-3.5' />
                    </Link>
                  </Button>
                </div>
              </CardContent>
            </Card>
          </TabsContent>

          {/* Tab 3: 刊例毛利安全带 */}
          <TabsContent value='pricing' className='mt-4'>
            <Card>
              <CardHeader>
                <CardTitle className='text-sm font-semibold'>确定性刊例底价与安全毛利区间</CardTitle>
                <CardDescription className='text-xs'>
                  超出 BD 红线自动触发 LangGraph interrupt() 审批中断
                </CardDescription>
              </CardHeader>
              <CardContent className='space-y-3'>
                {(data?.pricing_policies ?? []).map((p) => {
                  const unit = p.billing_mode === 'CPS' ? '%' : '元'
                  return (
                    <div key={p.id} className='space-y-2.5 rounded-xl border bg-background/80 p-4 text-xs'>
                      <div className='flex items-center justify-between'>
                        <span className='text-sm font-semibold'>
                          {p.product_category} ({p.billing_mode})
                        </span>
                        <Badge variant='outline' className='font-num'>
                          {p.settlement_cycle} · 起投 ¥{p.min_daily_budget.toLocaleString()}
                        </Badge>
                      </div>
                      <div className='grid grid-cols-3 gap-2 rounded-lg bg-secondary/45 p-2.5 font-num'>
                        <div>
                          <div className='text-[10px] text-muted-foreground'>渠道成本底线</div>
                          <div className='font-semibold'>
                            {p.channel_floor_quote}
                            {unit}
                          </div>
                        </div>
                        <div>
                          <div className='text-[10px] text-muted-foreground'>标准刊例价</div>
                          <div className='font-semibold text-[var(--brand-sage)]'>
                            {p.standard_quote}
                            {unit}
                          </div>
                        </div>
                        <div>
                          <div className='text-[10px] text-muted-foreground'>BD 审批红线</div>
                          <div className='font-semibold text-[var(--brand-clay)]'>
                            {p.bd_limit_quote}
                            {unit}
                          </div>
                        </div>
                      </div>
                      <p className='text-[11px] text-muted-foreground'>{p.notes}</p>
                    </div>
                  )
                })}
              </CardContent>
            </Card>
          </TabsContent>

          {/* Tab 4: 话术 SOP 与告警阈值热更新 */}
          <TabsContent value='rules' className='mt-4'>
            <Card>
              <CardHeader>
                <CardTitle className='text-sm font-semibold'>Agent 话术 SOP 与风控阈值热更新</CardTitle>
              </CardHeader>
              <CardContent className='space-y-4'>
                <div className='space-y-1.5'>
                  <Label className='text-xs'>商务对话 Agent System Prompt（话术 SOP）</Label>
                  <Textarea
                    rows={8}
                    className='text-xs leading-relaxed'
                    value={salesPrompt}
                    onChange={(e) => updateDraft('salesPrompt', e.target.value)}
                  />
                </div>
                <div className='grid gap-4 sm:grid-cols-4'>
                  <div className='space-y-1.5'>
                    <Label className='text-xs'>空耗熔断 (元/h)</Label>
                    <Input className='font-num' value={emptySpendTh} onChange={(e) => updateDraft('emptySpendTh', e.target.value)} />
                  </div>
                  <div className='space-y-1.5'>
                    <Label className='text-xs'>CVR 暴跌阈值</Label>
                    <Input className='font-num' value={cvrDropTh} onChange={(e) => updateDraft('cvrDropTh', e.target.value)} />
                  </div>
                  <div className='space-y-1.5'>
                    <Label className='text-xs'>核减红线 (%)</Label>
                    <Input className='font-num' value={deductionTh} onChange={(e) => updateDraft('deductionTh', e.target.value)} />
                  </div>
                  <div className='space-y-1.5'>
                    <Label className='text-xs'>续约预警 (天)</Label>
                    <Input className='font-num' value={renewalDays} onChange={(e) => updateDraft('renewalDays', e.target.value)} />
                  </div>
                </div>
                <Button size='sm' onClick={() => saveRulesMutation.mutate()} disabled={saveRulesMutation.isPending}>
                  保存规则并热更新
                </Button>
              </CardContent>
            </Card>
          </TabsContent>

          {/* Tab 5: 多租户与审计日志 */}
          <TabsContent value='audit' className='mt-4 space-y-4'>
            {data?.is_internal && (
              <Card>
                <CardHeader>
                  <CardTitle className='text-sm font-semibold'>SaaS 多租户套餐与配额</CardTitle>
                </CardHeader>
                <CardContent className='grid gap-3 md:grid-cols-3'>
                  {data.tenants.map((t) => {
                    const pct = Math.min(100, Math.round((t.used_chats / Math.max(t.monthly_quota_chats, 1)) * 100))
                    return (
                      <div key={t.id} className='space-y-2 rounded-xl border bg-background/80 p-3.5 text-xs'>
                        <div className='flex items-center justify-between font-semibold'>
                          <span className='truncate'>{t.name}</span>
                          <Badge variant='outline'>{t.plan_tier}</Badge>
                        </div>
                        <div className='h-1.5 w-full overflow-hidden rounded-full bg-secondary'>
                          <div className='h-full rounded-full bg-[var(--brand-clay)]' style={{ width: `${pct}%` }} />
                        </div>
                        <div className='font-num text-[11px] text-muted-foreground'>
                          本月对话配额：{t.used_chats.toLocaleString()} / {t.monthly_quota_chats.toLocaleString()}
                        </div>
                      </div>
                    )
                  })}
                </CardContent>
              </Card>
            )}

            <Card>
              <CardHeader>
                <CardTitle className='text-sm font-semibold'>操作审计日志</CardTitle>
              </CardHeader>
              <CardContent className='divide-y divide-border/70'>
                {(data?.audit_logs ?? []).map((log) => (
                  <div
                    key={log.id}
                    className='flex items-center justify-between py-2.5 text-xs'
                  >
                    <div>
                      <span className='font-semibold'>{log.actor_name}</span>{' '}
                      <Badge variant='outline' className='mx-1 font-num text-[10px]'>
                        {log.action}
                      </Badge>
                      <span className='text-muted-foreground'>{log.resource_type}</span>
                    </div>
                    <span className='font-num text-[11px] text-muted-foreground'>
                      {new Date(log.created_at).toLocaleString()}
                    </span>
                  </div>
                ))}
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value='mcp'>
            <McpServerTab />
          </TabsContent>
        </Tabs>
      </Main>
    </>
  )
}
