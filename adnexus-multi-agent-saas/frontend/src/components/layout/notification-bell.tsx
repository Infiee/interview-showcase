import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import {
  AlertTriangle,
  Bell,
  CheckCheck,
  CheckCircle2,
  ChevronRight,
  ClipboardCheck,
  ShieldAlert,
} from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from '@/components/ui/popover'

type NotificationKind = 'approval' | 'alert' | 'sop'
type FilterTab = 'all' | NotificationKind

interface NotificationItem {
  id: string
  raw_id?: string
  kind: NotificationKind
  severity?: 'critical' | 'high' | 'medium' | string
  tag?: string
  title: string
  description: string
  link: string
  created_at: string
  due_at?: string
}

interface NotificationsResponse {
  unread_count: number
  counts?: {
    all: number
    approval: number
    alert: number
    sop: number
  }
  items: NotificationItem[]
}

function formatRelativeTime(isoString: string): string {
  const ts = Date.parse(isoString)
  if (Number.isNaN(ts)) return ''
  const diffMs = Date.now() - ts
  if (diffMs < 0) return '待处理'
  const diffMin = Math.floor(diffMs / 60000)
  if (diffMin < 1) return '刚刚'
  if (diffMin < 60) return `${diffMin} 分钟前`
  const diffHr = Math.floor(diffMin / 60)
  if (diffHr < 24) return `${diffHr} 小时前`
  const d = new Date(ts)
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  const hh = String(d.getHours()).padStart(2, '0')
  const min = String(d.getMinutes()).padStart(2, '0')
  return `${mm}-${dd} ${hh}:${min}`
}

const KIND_META: Record<
  NotificationKind,
  {
    icon: typeof ShieldAlert
    tileClass: string
    tagClass: string
    defaultTag: string
  }
> = {
  approval: {
    icon: ShieldAlert,
    tileClass:
      'border-amber-500/25 bg-amber-500/10 text-amber-700 dark:text-amber-400',
    tagClass:
      'border-amber-500/30 bg-amber-500/10 text-amber-800 dark:text-amber-300',
    defaultTag: '待主管特批',
  },
  alert: {
    icon: AlertTriangle,
    tileClass:
      'border-red-500/25 bg-red-500/10 text-red-600 dark:text-red-400',
    tagClass:
      'border-red-500/25 bg-red-500/10 text-red-700 dark:text-red-300',
    defaultTag: '风控告警',
  },
  sop: {
    icon: ClipboardCheck,
    tileClass:
      'border-emerald-600/25 bg-emerald-600/10 text-[var(--brand-sage)]',
    tagClass:
      'border-emerald-600/25 bg-emerald-600/10 text-[var(--brand-sage)]',
    defaultTag: '跟进 SOP',
  },
}

export function NotificationBell() {
  const [open, setOpen] = useState(false)
  const [activeTab, setActiveTab] = useState<FilterTab>('all')
  const queryClient = useQueryClient()

  const { data } = useQuery({
    queryKey: ['notifications'],
    queryFn: async () =>
      (await api.get<NotificationsResponse>('/dashboard/notifications')).data,
    refetchInterval: 15000,
  })

  const markAllRead = useMutation({
    mutationFn: async () =>
      (await api.post<{ resolved_count: number }>('/dashboard/notifications/read-all')).data,
    onSuccess: (res) => {
      toast.success(`已归档 ${res.resolved_count} 条风控告警`)
      void queryClient.invalidateQueries({ queryKey: ['notifications'] })
      void queryClient.invalidateQueries({ queryKey: ['dashboard-overview'] })
      void queryClient.invalidateQueries({ queryKey: ['reports-overview'] })
    },
    onError: () => {
      toast.error('标记已读失败，请稍后重试')
    },
  })

  const items = data?.items ?? []
  const count = data?.unread_count ?? items.length
  const counts = data?.counts ?? {
    all: items.length,
    approval: items.filter((i) => i.kind === 'approval').length,
    alert: items.filter((i) => i.kind === 'alert').length,
    sop: items.filter((i) => i.kind === 'sop').length,
  }

  const filteredItems =
    activeTab === 'all' ? items : items.filter((item) => item.kind === activeTab)

  const tabs: { key: FilterTab; label: string; count: number }[] = [
    { key: 'all', label: '全部', count: counts.all },
    { key: 'approval', label: '待特批', count: counts.approval },
    { key: 'alert', label: '风控告警', count: counts.alert },
    { key: 'sop', label: '跟进 SOP', count: counts.sop },
  ]

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          variant='outline'
          size='icon'
          aria-label='打开 Agent 实时协同通知中心'
          className='relative h-9 w-9 rounded-xl border-border/80 bg-background/80 hover:bg-secondary/80'
        >
          <Bell className='h-4 w-4' />
          {count > 0 && (
            <span className='font-num absolute -top-1 -right-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-[var(--brand-clay)] px-1 text-[10px] font-semibold text-white shadow-xs'>
              {count > 99 ? '99+' : count}
            </span>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align='end'
        sideOffset={8}
        className='w-[420px] max-w-[calc(100vw-2rem)] overflow-hidden rounded-2xl border border-border/90 bg-popover p-0 text-popover-foreground shadow-xl'
      >
        <div className='flex items-center justify-between gap-2 border-b border-border/70 bg-muted/30 px-4 py-3'>
          <div className='flex min-w-0 items-center gap-2'>
            <span className='truncate text-[13.5px] font-semibold tracking-tight text-foreground'>
              协同通知中心
            </span>
            <span className='font-num inline-flex shrink-0 items-center rounded-full border border-border/80 bg-background px-2 py-0.5 text-[11px] font-medium text-muted-foreground'>
              {count} 条待处理
            </span>
          </div>
          {counts.alert > 0 && (
            <button
              type='button'
              disabled={markAllRead.isPending}
              onClick={() => markAllRead.mutate()}
              className='inline-flex shrink-0 items-center gap-1 rounded-lg px-2 py-1 text-[11.5px] font-medium text-[var(--brand-clay)] transition-colors hover:bg-[var(--brand-clay-soft)] disabled:opacity-50'
            >
              <CheckCheck className='h-3.5 w-3.5' />
              告警全部已读
            </button>
          )}
        </div>

        <div className='flex items-center gap-1 border-b border-border/60 bg-background/60 px-3 py-2'>
          {tabs.map((tab) => {
            const isActive = activeTab === tab.key
            return (
              <button
                key={tab.key}
                type='button'
                onClick={() => setActiveTab(tab.key)}
                className={cn(
                  'inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-[11.5px] font-medium transition-colors',
                  isActive
                    ? 'bg-secondary text-foreground shadow-2xs'
                    : 'text-muted-foreground hover:bg-muted/60 hover:text-foreground'
                )}
              >
                <span>{tab.label}</span>
                <span
                  className={cn(
                    'font-num rounded-full px-1.5 py-0 text-[10px]',
                    isActive
                      ? 'bg-background text-foreground'
                      : 'bg-muted text-muted-foreground'
                  )}
                >
                  {tab.count}
                </span>
              </button>
            )
          })}
        </div>

        <div className='max-h-[400px] divide-y divide-border/60 overflow-x-hidden overflow-y-auto overscroll-contain'>
          {filteredItems.length === 0 ? (
            <div className='flex flex-col items-center justify-center px-4 py-10 text-center text-xs text-muted-foreground'>
              <CheckCircle2 className='mb-2 h-6 w-6 text-[var(--brand-sage)]' />
              {items.length === 0
                ? '当前无异常告警或待审批中断'
                : '该分类下暂无待处理通知'}
            </div>
          ) : (
            filteredItems.map((item) => {
              const meta = KIND_META[item.kind] ?? KIND_META.alert
              const Icon = meta.icon
              const tagLabel = item.tag || meta.defaultTag

              return (
                <Link
                  key={item.id}
                  to={item.link}
                  onClick={() => setOpen(false)}
                  className='group flex w-full min-w-0 items-start gap-3 px-4 py-3.5 transition-colors hover:bg-muted/50'
                >
                  <div
                    className={cn(
                      'mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border',
                      meta.tileClass
                    )}
                  >
                    <Icon className='h-4 w-4' />
                  </div>
                  <div className='min-w-0 flex-1'>
                    <div className='mb-1 flex items-center justify-between gap-2'>
                      <span
                        className={cn(
                          'inline-flex max-w-full truncate rounded-md border px-1.5 py-0.5 text-[10.5px] font-medium leading-none',
                          meta.tagClass
                        )}
                      >
                        {tagLabel}
                      </span>
                      <div className='flex shrink-0 items-center gap-1 text-[11px] text-muted-foreground'>
                        <span className='font-num'>
                          {formatRelativeTime(item.created_at)}
                        </span>
                        <ChevronRight className='h-3 w-3 opacity-0 transition-opacity group-hover:opacity-70' />
                      </div>
                    </div>
                    <p className='line-clamp-2 break-words text-[13px] font-semibold leading-snug text-foreground'>
                      {item.title}
                    </p>
                    <p className='mt-1 line-clamp-2 break-words text-[12px] leading-relaxed text-muted-foreground'>
                      {item.description}
                    </p>
                  </div>
                </Link>
              )
            })
          )}
        </div>
      </PopoverContent>
    </Popover>
  )
}
