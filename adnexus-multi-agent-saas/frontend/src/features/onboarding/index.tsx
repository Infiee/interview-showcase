import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  CheckCircle2,
  Copy,
  Eye,
  EyeOff,
  FileCheck2,
  KeyRound,
  Send,
} from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useAuthStore } from '@/stores/auth-store'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { AdNexusHeader } from '@/components/layout/adnexus-header'
import { Main } from '@/components/layout/main'

interface OnboardingApp {
  id: string
  company_name: string
  business_license_no: string
  qualification_status: string
  contract_status: string
  api_key: string
  api_secret: string
  postback_url: string
  test_callback_count: number
  last_callback_at: string | null
}

interface CallbackTestResult {
  status: string
  verified: boolean
  signed_query: string
  test_callback_count: number
  message: string
}

export function OnboardingPage() {
  const queryClient = useQueryClient()
  const user = useAuthStore((s) => s.auth.user)
  const isInternal = user?.role !== 'advertiser'

  const [companyName, setCompanyName] = useState('飞跃短剧传媒有限公司')
  const [licenseNo, setLicenseNo] = useState('91110108MA019X7721')
  const [postbackUrl, setPostbackUrl] = useState('https://track.feiyue.tv/s2s/adnexus')
  const [clickId, setClickId] = useState('clk_20261202_demo_001')
  const [amount, setAmount] = useState('99.00')
  const [revealedIds, setRevealedIds] = useState<Record<string, boolean>>({})
  const [callbackOutput, setCallbackOutput] = useState<CallbackTestResult | null>(null)

  const { data: apps = [] } = useQuery({
    queryKey: ['onboarding-apps'],
    queryFn: async () => (await api.get<OnboardingApp[]>('/onboarding/applications')).data,
  })

  const createMutation = useMutation({
    mutationFn: async () =>
      (
        await api.post('/onboarding/applications', {
          company_name: companyName,
          business_license_no: licenseNo,
          postback_url: postbackUrl,
        })
      ).data,
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['onboarding-apps'] })
      toast.success(`自助开户申请已提交！分配 API Key: ${res.api_key}`)
    },
  })

  const reviewMutation = useMutation({
    mutationFn: async ({
      id,
      qualification_status,
      contract_status,
    }: {
      id: string
      qualification_status: string
      contract_status: string
    }) =>
      (
        await api.patch(`/onboarding/applications/${id}/review`, {
          qualification_status,
          contract_status,
        })
      ).data,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['onboarding-apps'] })
      toast.success('资质与合同状态已更新')
    },
  })

  const callbackTestMutation = useMutation({
    mutationFn: async (appId: string) =>
      (
        await api.post<CallbackTestResult>('/onboarding/callback-test', {
          application_id: appId,
          click_id: clickId,
          event_type: 'pay',
          amount: Number(amount || 99),
        })
      ).data,
    onSuccess: (res) => {
      setCallbackOutput(res)
      queryClient.invalidateQueries({ queryKey: ['onboarding-apps'] })
      toast.success('S2S Postback 归因签名联调成功！')
    },
  })

  const primaryApp = apps[0]
  const currentStep = !primaryApp
    ? 1
    : primaryApp.qualification_status !== 'approved'
      ? 2
      : primaryApp.contract_status !== 'signed'
        ? 3
        : primaryApp.test_callback_count > 0
          ? 4
          : 3

  const steps = [
    { idx: 1, title: '资质提交', desc: '企业主体与营业执照' },
    { idx: 2, title: '商务初审', desc: '审核开户准入资格' },
    { idx: 3, title: '协议签署', desc: '结算账期与扣量条款' },
    { idx: 4, title: 'S2S 归因跑通', desc: 'Postback HMAC 联调' },
  ]

  const copyText = (val: string, label: string) => {
    void navigator.clipboard.writeText(val)
    toast.success(`已复制 ${label}`)
  }

  return (
    <>
      <AdNexusHeader
        title='甲方自助入驻与 API 授权'
        subtitle='四步开户步进条 · 开发者凭证保险库 · S2S Postback 签名联调台'
      />

      <Main className='space-y-5'>
        {/* 顶部四阶段开户步进条 */}
        <Card>
          <CardContent className='grid gap-3 py-1 sm:grid-cols-4'>
            {steps.map((s) => {
              const done = s.idx <= currentStep
              return (
                <div
                  key={s.idx}
                  className={`flex items-center gap-3 rounded-xl border p-3 transition-colors ${
                    done ? 'border-[var(--brand-sage)]/35 bg-[var(--brand-sage-soft)]/50' : 'bg-muted/30 opacity-70'
                  }`}
                >
                  <span
                    className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full font-num text-xs font-semibold ${
                      done
                        ? 'bg-[var(--brand-sage)] text-white'
                        : 'bg-secondary text-muted-foreground'
                    }`}
                  >
                    {done ? '✓' : `0${s.idx}`}
                  </span>
                  <div className='min-w-0'>
                    <div className='truncate text-xs font-semibold'>{s.title}</div>
                    <div className='truncate text-[11px] text-muted-foreground'>{s.desc}</div>
                  </div>
                </div>
              )
            })}
          </CardContent>
        </Card>

        <div className='grid gap-5 lg:grid-cols-12'>
          <Card className='lg:col-span-5'>
            <CardHeader>
              <CardTitle className='flex items-center gap-2 text-sm font-semibold'>
                <FileCheck2 className='h-4 w-4 text-[var(--brand-clay)]' />
                提交新开户主体
              </CardTitle>
              <CardDescription className='text-xs'>
                提交后自动签发 HMAC S2S 归因联调凭证
              </CardDescription>
            </CardHeader>
            <CardContent className='space-y-3.5'>
              <div className='space-y-1.5'>
                <Label className='text-xs'>广告主公司全称</Label>
                <Input value={companyName} onChange={(e) => setCompanyName(e.target.value)} />
              </div>
              <div className='space-y-1.5'>
                <Label className='text-xs'>统一社会信用代码</Label>
                <Input className='font-num' value={licenseNo} onChange={(e) => setLicenseNo(e.target.value)} />
              </div>
              <div className='space-y-1.5'>
                <Label className='text-xs'>S2S 回调地址（Postback URL）</Label>
                <Input className='font-num text-xs' value={postbackUrl} onChange={(e) => setPostbackUrl(e.target.value)} />
              </div>
              <Button
                className='w-full'
                onClick={() => createMutation.mutate()}
                disabled={createMutation.isPending}
              >
                生成专属 API 凭证并提交
              </Button>
            </CardContent>
          </Card>

          <Card className='lg:col-span-7'>
            <CardHeader>
              <CardTitle className='flex items-center gap-2 text-sm font-semibold'>
                <KeyRound className='h-4 w-4 text-[var(--brand-clay)]' />
                开发者凭证保险库与 S2S 联调器
              </CardTitle>
            </CardHeader>
            <CardContent className='space-y-4'>
              <div className='grid gap-2.5 sm:grid-cols-2'>
                <div className='space-y-1'>
                  <Label className='text-[11px] text-muted-foreground'>测试 Click ID</Label>
                  <Input className='h-8 font-num text-xs' value={clickId} onChange={(e) => setClickId(e.target.value)} />
                </div>
                <div className='space-y-1'>
                  <Label className='text-[11px] text-muted-foreground'>测试付费金额 (元)</Label>
                  <Input className='h-8 font-num text-xs' value={amount} onChange={(e) => setAmount(e.target.value)} />
                </div>
              </div>

              <div className='space-y-3'>
                {apps.map((app) => {
                  const revealed = Boolean(revealedIds[app.id])
                  return (
                    <div key={app.id} className='space-y-3 rounded-xl border bg-background/70 p-3.5 text-xs'>
                      <div className='flex flex-wrap items-center justify-between gap-2'>
                        <div>
                          <span className='text-sm font-semibold'>{app.company_name}</span>
                          <span className='ms-2 font-num text-[11px] text-muted-foreground'>
                            {app.business_license_no}
                          </span>
                        </div>
                        <div className='flex gap-1.5'>
                          <Badge variant={app.qualification_status === 'approved' ? 'default' : 'secondary'} className='text-[10px]'>
                            资质：{app.qualification_status}
                          </Badge>
                          <Badge variant='outline' className='text-[10px]'>
                            合同：{app.contract_status}
                          </Badge>
                        </div>
                      </div>

                      <div className='space-y-1.5 rounded-lg border bg-secondary/40 p-2.5 font-num text-[11px]'>
                        <div className='flex items-center justify-between gap-2'>
                          <span className='truncate'>API_KEY: {app.api_key}</span>
                          <button
                            type='button'
                            onClick={() => copyText(app.api_key, 'API_KEY')}
                            className='text-muted-foreground hover:text-foreground'
                          >
                            <Copy className='h-3.5 w-3.5' />
                          </button>
                        </div>
                        <div className='flex items-center justify-between gap-2'>
                          <span className='truncate'>
                            SECRET: {revealed ? app.api_secret : `${app.api_secret.slice(0, 7)}••••••••••••`}
                          </span>
                          <div className='flex items-center gap-2'>
                            <button
                              type='button'
                              onClick={() => setRevealedIds((p) => ({ ...p, [app.id]: !p[app.id] }))}
                              className='text-muted-foreground hover:text-foreground'
                            >
                              {revealed ? <EyeOff className='h-3.5 w-3.5' /> : <Eye className='h-3.5 w-3.5' />}
                            </button>
                            <button
                              type='button'
                              onClick={() => copyText(app.api_secret, 'API_SECRET')}
                              className='text-muted-foreground hover:text-foreground'
                            >
                              <Copy className='h-3.5 w-3.5' />
                            </button>
                          </div>
                        </div>
                        <div className='text-muted-foreground'>
                          累计 S2S 联调通过次数：{app.test_callback_count}
                        </div>
                      </div>

                      <div className='flex flex-wrap gap-2'>
                        <Button
                          size='sm'
                          className='h-7 text-xs'
                          onClick={() => callbackTestMutation.mutate(app.id)}
                        >
                          <Send className='me-1 h-3 w-3' />
                          发送 HMAC 联调测试
                        </Button>
                        {isInternal && app.qualification_status !== 'approved' && (
                          <Button
                            size='sm'
                            variant='outline'
                            className='h-7 text-xs'
                            onClick={() =>
                              reviewMutation.mutate({
                                id: app.id,
                                qualification_status: 'approved',
                                contract_status: 'signed',
                              })
                            }
                          >
                            <CheckCircle2 className='me-1 h-3 w-3' />
                            审核通过并签署
                          </Button>
                        )}
                      </div>
                    </div>
                  )
                })}
              </div>

              {callbackOutput && (
                <div className='space-y-1.5 rounded-xl border border-[var(--brand-sage)]/35 bg-[var(--brand-sage-soft)]/50 p-3 text-xs'>
                  <div className='flex items-center justify-between font-semibold text-[var(--brand-sage)]'>
                    <span>✓ {callbackOutput.message}</span>
                    <span className='font-num'>累计 {callbackOutput.test_callback_count} 次</span>
                  </div>
                  <div className='break-all font-num text-[11px] text-muted-foreground'>
                    {callbackOutput.signed_query}
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </Main>
    </>
  )
}
