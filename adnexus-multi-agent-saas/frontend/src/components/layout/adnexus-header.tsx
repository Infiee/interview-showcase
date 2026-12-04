import { Info } from 'lucide-react'
import { useAuthStore } from '@/stores/auth-store'
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import { Header } from '@/components/layout/header'
import { NotificationBell } from '@/components/layout/notification-bell'
import { ProfileDropdown } from '@/components/profile-dropdown'
import { ThemeSwitch } from '@/components/theme-switch'

interface AdNexusHeaderProps {
  title: string
  subtitle?: string
  actions?: React.ReactNode
}

export function AdNexusHeader({ title, subtitle, actions }: AdNexusHeaderProps) {
  const user = useAuthStore((s) => s.auth.user)
  const isAdvertiser = user?.role === 'advertiser'

  return (
    <Header fixed>
      <div className='flex min-w-0 flex-1 items-center justify-between gap-4'>
        <div className='flex min-w-0 items-center gap-2.5'>
          <h1 className='truncate text-[15px] font-semibold tracking-tight text-foreground sm:text-base'>
            {title}
          </h1>

          {subtitle && (
            <TooltipProvider>
              <Tooltip>
                <TooltipTrigger asChild>
                  <button
                    type='button'
                    className='hidden text-muted-foreground/70 transition-colors hover:text-foreground md:inline-flex'
                    aria-label='模块说明'
                  >
                    <Info className='h-3.5 w-3.5' />
                  </button>
                </TooltipTrigger>
                <TooltipContent side='bottom' className='max-w-xs text-xs'>
                  {subtitle}
                </TooltipContent>
              </Tooltip>
            </TooltipProvider>
          )}

          {user && (
            <span className='hidden items-center gap-1.5 rounded-full border border-border/80 bg-secondary/70 px-2.5 py-0.5 text-[11px] font-medium text-secondary-foreground sm:inline-flex'>
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  isAdvertiser ? 'bg-amber-500' : 'bg-[var(--brand-sage)]'
                }`}
              />
              {isAdvertiser ? `RLS 隔离 · ${user.tenant_name}` : `${user.name} · 全盘视图`}
            </span>
          )}
        </div>

        <div className='flex items-center gap-2'>
          {actions}
          <NotificationBell />
          <ThemeSwitch />
          <ProfileDropdown />
        </div>
      </div>
    </Header>
  )
}
