import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Building2, ChevronsUpDown, ShieldCheck, UserCheck } from 'lucide-react'
import { toast } from 'sonner'
import { api, switchPersonaByEmail, type DemoPersona } from '@/lib/api'
import { useAuthStore } from '@/stores/auth-store'
import { Badge } from '@/components/ui/badge'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import {
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from '@/components/ui/sidebar'

const ROLE_LABELS: Record<string, string> = {
  super_admin: '超管视角',
  internal_bd: '内部商务',
  advertiser: '甲方隔离',
}

export function PersonaSwitcher() {
  const { isMobile } = useSidebar()
  const queryClient = useQueryClient()
  const user = useAuthStore((s) => s.auth.user)

  const { data: personas = [] } = useQuery({
    queryKey: ['demo-personas'],
    queryFn: async () => (await api.get<DemoPersona[]>('/auth/demo-personas')).data,
  })

  const handleSwitch = async (p: DemoPersona) => {
    try {
      const next = await switchPersonaByEmail(p.email)
      await queryClient.invalidateQueries()
      toast.success(`已切换演示视角：${next.name}（${ROLE_LABELS[next.role] ?? next.role}）`)
    } catch {
      toast.error('视角切换失败，请确认后端服务已启动')
    }
  }

  const RoleIcon =
    user?.role === 'advertiser' ? Building2 : user?.role === 'internal_bd' ? UserCheck : ShieldCheck

  return (
    <SidebarMenu>
      <SidebarMenuItem>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <SidebarMenuButton
              size='lg'
              className='rounded-xl border border-transparent transition-colors hover:border-sidebar-border data-[state=open]:border-sidebar-border data-[state=open]:bg-sidebar-accent'
            >
              <div className='flex aspect-square size-8 items-center justify-center rounded-lg bg-[var(--brand-clay)] text-white shadow-xs'>
                <RoleIcon className='size-4' />
              </div>
              <div className='grid flex-1 text-start text-sm leading-tight'>
                <span className='truncate font-semibold tracking-tight'>
                  {user?.name ?? 'AdNexus 智联商务通'}
                </span>
                <span className='truncate text-[11px] text-muted-foreground'>
                  {user ? `${ROLE_LABELS[user.role] ?? user.role} · ${user.tenant_name}` : '加载身份...'}
                </span>
              </div>
              <ChevronsUpDown className='ms-auto size-4 text-muted-foreground' />
            </SidebarMenuButton>
          </DropdownMenuTrigger>
          <DropdownMenuContent
            className='w-(--radix-dropdown-menu-trigger-width) min-w-72 rounded-xl border-border/90 p-1.5 shadow-lg'
            align='start'
            side={isMobile ? 'bottom' : 'right'}
            sideOffset={6}
          >
            <DropdownMenuLabel className='px-2 py-1.5 text-[11px] font-medium text-muted-foreground'>
              1-Click 演示视角秒切（PG18 RLS 隔离）
            </DropdownMenuLabel>
            <DropdownMenuSeparator />
            {personas.map((p) => {
              const isActive = p.email === user?.email
              return (
                <DropdownMenuItem
                  key={p.email}
                  onClick={() => handleSwitch(p)}
                  className={`flex cursor-pointer items-center justify-between gap-2 rounded-lg p-2 ${
                    isActive ? 'bg-secondary/80' : ''
                  }`}
                >
                  <div className='flex items-center gap-2 min-w-0'>
                    <span
                      className={`h-2 w-2 shrink-0 rounded-full ${
                        p.role === 'advertiser'
                          ? 'bg-amber-500'
                          : p.role === 'internal_bd'
                            ? 'bg-sky-500'
                            : 'bg-[var(--brand-sage)]'
                      }`}
                    />
                    <div className='flex min-w-0 flex-col'>
                      <span className='truncate text-sm font-medium'>{p.name}</span>
                      <span className='truncate text-[11px] text-muted-foreground'>
                        {p.tenant_name}
                      </span>
                    </div>
                  </div>
                  <Badge
                    variant={p.role === 'advertiser' ? 'secondary' : 'outline'}
                    className='shrink-0 text-[10px]'
                  >
                    {ROLE_LABELS[p.role] ?? p.role}
                  </Badge>
                </DropdownMenuItem>
              )
            })}
          </DropdownMenuContent>
        </DropdownMenu>
      </SidebarMenuItem>
    </SidebarMenu>
  )
}
