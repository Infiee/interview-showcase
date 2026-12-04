import { useState } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { Building2, ShieldCheck, UserCheck } from 'lucide-react'
import { toast } from 'sonner'
import { api, switchPersonaByEmail } from '@/lib/api'
import { useAuthStore, type AuthUser } from '@/stores/auth-store'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { AuthLayout } from '../auth-layout'

export function SignIn() {
  const navigate = useNavigate()
  const setSession = useAuthStore((s) => s.auth.setSession)
  const [email, setEmail] = useState('director@adnexus.cn')
  const [password, setPassword] = useState('AdNexus@2026')
  const [loading, setLoading] = useState(false)

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault()
    setLoading(true)
    try {
      const res = await api.post<{ access_token: string; user: AuthUser }>('/auth/login', {
        email,
        password,
      })
      setSession(res.data.access_token, res.data.user)
      toast.success(`欢迎回来，${res.data.user.name}`)
      navigate({ to: '/' })
    } catch {
      toast.error('邮箱或密码错误')
    } finally {
      setLoading(false)
    }
  }

  const quickLogin = async (targetEmail: string) => {
    setLoading(true)
    try {
      const u = await switchPersonaByEmail(targetEmail)
      toast.success(`已进入演示视角：${u.name}`)
      navigate({ to: '/' })
    } catch {
      toast.error('快速登录失败，请确认后端服务已就绪')
    } finally {
      setLoading(false)
    }
  }

  return (
    <AuthLayout>
      <Card className='max-w-md gap-4'>
        <CardHeader>
          <CardTitle className='text-lg tracking-tight'>AdNexus 智联商务通</CardTitle>
          <CardDescription>
            面向广告联盟的多 Agent 智能商务与数据运营 SaaS 平台
          </CardDescription>
        </CardHeader>
        <CardContent className='space-y-4'>
          <form onSubmit={handleLogin} className='space-y-3'>
            <div className='space-y-1.5'>
              <Label>工作邮箱</Label>
              <Input value={email} onChange={(e) => setEmail(e.target.value)} />
            </div>
            <div className='space-y-1.5'>
              <Label>登录密码</Label>
              <Input
                type='password'
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </div>
            <Button type='submit' className='w-full' disabled={loading}>
              {loading ? '正在登录...' : '账号登录'}
            </Button>
          </form>

          <div className='space-y-2 border-t pt-3'>
            <p className='text-xs font-medium text-muted-foreground'>
              面试演示快捷通道（一键体验 PG18 RLS 多租户权限隔离）：
            </p>
            <div className='grid gap-2'>
              <Button
                type='button'
                variant='outline'
                size='sm'
                className='justify-start'
                disabled={loading}
                onClick={() => quickLogin('director@adnexus.cn')}
              >
                <ShieldCheck className='me-2 h-4 w-4 text-primary' />
                林总监 - 联盟超级管理员（全盘毛利 + 特批权限）
              </Button>
              <Button
                type='button'
                variant='outline'
                size='sm'
                className='justify-start'
                disabled={loading}
                onClick={() => quickLogin('bd@adnexus.cn')}
              >
                <UserCheck className='me-2 h-4 w-4 text-emerald-500' />
                王商务 - 短剧/手游内部商务顾问
              </Button>
              <Button
                type='button'
                variant='outline'
                size='sm'
                className='justify-start'
                disabled={loading}
                onClick={() => quickLogin('chen@xingchen.tv')}
              >
                <Building2 className='me-2 h-4 w-4 text-amber-500' />
                陈总 - 星辰短剧（甲方隔离视角 · 成本脱敏）
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>
    </AuthLayout>
  )
}
