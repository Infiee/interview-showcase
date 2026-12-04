import { useEffect, useState } from 'react'
import { ensureAuthSession } from '@/lib/api'
import { AuthenticatedLayout } from '@/components/layout/authenticated-layout'

export function AuthenticatedShell() {
  const [ready, setReady] = useState(false)

  useEffect(() => {
    ensureAuthSession()
      .catch(() => {})
      .finally(() => setReady(true))
  }, [])

  if (!ready) {
    return (
      <div className='flex h-screen w-screen items-center justify-center text-sm text-muted-foreground'>
        正在初始化 AdNexus 多租户会话与 RLS 权限上下文...
      </div>
    )
  }

  return <AuthenticatedLayout />
}
